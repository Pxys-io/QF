"""HealthOS application factory (Flask + SQLite + server-rendered HTMX-friendly UI)."""

import logging
import os
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # optional in minimal deployments
    pass

from flask import (Flask, jsonify, redirect, render_template, request,
                   send_from_directory)
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from hms.config import DevelopmentConfig, ProductionConfig, TestingConfig, config as config_map
from hms.extensions import csrf, db, login_manager, migrate


def create_app(config_name=None, auto_migrate=True):
    app = Flask(__name__, template_folder='../templates', static_folder='../static')
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    config_name = config_name or os.environ.get('FLASK_ENV', 'development')
    app.config.from_object(config_map.get(config_name, DevelopmentConfig))

    # Session idle/absolute limits may be configured in qf/auth.yaml; explicit
    # environment variables still win.
    try:
        from hms.services.qf_auth import load_auth_yaml
        session_policy = (load_auth_yaml().get('auth') or {}).get('session') or {}
        if (not os.environ.get('SESSION_IDLE_TIMEOUT_MINUTES')
                and session_policy.get('idle_minutes')):
            app.config['SESSION_IDLE_TIMEOUT_MINUTES'] = int(
                session_policy['idle_minutes'])
        if (not os.environ.get('SESSION_ABSOLUTE_TIMEOUT_HOURS')
                and session_policy.get('absolute_hours')):
            app.config['SESSION_ABSOLUTE_TIMEOUT_HOURS'] = int(
                session_policy['absolute_hours'])
    except Exception:
        pass

    if os.environ.get('DATABASE_URL'):
        uri = os.environ['DATABASE_URL']
        if uri.startswith('postgres://'):
            uri = uri.replace('postgres://', 'postgresql://', 1)
        app.config['SQLALCHEMY_DATABASE_URI'] = uri
        if uri.startswith('sqlite'):
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'connect_args': {'timeout': 30}}

    app.secret_key = app.config.get('SECRET_KEY') or 'dev-only-secret'

    logging.basicConfig(level=logging.INFO)
    app.logger.setLevel(logging.INFO)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    # Must register before Flask-WTF so bearer-token authorization/scope
    # rejection runs before CSRF validation on API requests.
    _register_auth_security(app)
    csrf.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'
    login_manager.login_message_category = 'info'

    _register_filters(app)
    _register_blueprints(app)
    _register_system_routes(app)

    import hms.models  # noqa: F401  (register metadata)
    from hms.services.qf_connectors import load_packs
    from hms.services.pages import register_page_runtime

    load_packs()
    from hms.services.qf_models import load_schema_models
    load_schema_models()

    with app.app_context():
        ensure_upload_directories(app)
        # QF schema owns table creation and auto-migration (Plan 21). Safe,
        # idempotent and create-only: it never drops application data.
        if auto_migrate:
            _auto_migrate(app)
        # Qrokflow 1.1: make YAML-native queries/commands available even on a
        # fresh database that has not been seeded yet.
        register_page_runtime()

    return app


def _register_auth_security(app):
    """Bearer-token authentication/scope enforcement and session timeouts."""

    @app.before_request
    def enforce_enterprise_auth():
        from flask import flash, g, jsonify, redirect, request, session, url_for
        from flask_login import current_user, logout_user
        from hms.services import qf_auth
        from hms.services.qf_auth import AuthError

        if request.endpoint == 'static':
            return None

        header = request.headers.get('Authorization')
        if header:
            parts = header.split(None, 1)
            if (len(parts) != 2 or parts[0].lower() != 'bearer'
                    or not parts[1].strip()):
                return jsonify(error='Invalid authorization header.'), 401
            try:
                principal = qf_auth.authenticate_bearer(parts[1].strip())
            except AuthError as exc:
                return jsonify(error=exc.message), 401
            path = request.path or ''
            if path == '/auth/me':
                g.api_token_principal = principal
                g.api_token = principal.token
                g.api_token_scopes = qf_auth.parse_scopes(principal.token.scopes)
                return None
            # Token management, SSO and configuration endpoints are session
            # administrator surfaces; a bearer token can never reach them.
            if (path == '/auth' or path.startswith('/auth/')
                    or not path.startswith(('/q/api/', '/q/', '/api/'))):
                return jsonify(error='API tokens cannot access this route.'), 403
            scopes = qf_auth.parse_scopes(principal.token.scopes)
            allowed = False
            if path.startswith('/q/api/query/'):
                name = path[len('/q/api/query/'):].strip('/')
                allowed = qf_auth.scope_allows(scopes, 'query', name)
            elif path.startswith('/q/') and '/action/' in path:
                rest = path[len('/q/'):].split('/')
                if len(rest) >= 3 and rest[1] == 'action':
                    allowed = qf_auth.scope_allows(
                        scopes, 'action', rest[2], page=rest[0])
            elif path.startswith('/q/') and '/export/' in path:
                rest = path[len('/q/'):].split('/')
                if len(rest) >= 3 and rest[1] == 'export':
                    allowed = (qf_auth.scope_allows(
                        scopes, 'export', rest[2], page=rest[0])
                        or qf_auth.scope_allows(
                            scopes, 'query', rest[2], page=rest[0]))
            elif path.startswith('/api/'):
                allowed = any(str(scope).strip().lower() in
                              ('*', 'all', 'api', 'api:*')
                              for scope in scopes)
            if not allowed:
                return jsonify(error='This token scope does not permit this endpoint.'), 403
            g.api_token_principal = principal
            g.api_token = principal.token
            g.api_token_scopes = scopes
            return None

        if (current_user.is_authenticated
                and not getattr(current_user, 'is_api_token', False)):
            now = int(time.time())
            login_at = session.get('auth_login_at')
            last = session.get('last_activity')
            if login_at is None:
                login_at = now
                session['auth_login_at'] = now
            if last is None:
                last = now
                session['last_activity'] = now
            idle_limit = int(app.config.get('SESSION_IDLE_TIMEOUT_MINUTES') or 30) * 60
            abs_limit = int(app.config.get('SESSION_ABSOLUTE_TIMEOUT_HOURS') or 8) * 3600
            if now - int(last) > idle_limit or now - int(login_at) > abs_limit:
                uid = getattr(current_user, 'id', None)
                logout_user()
                session.clear()
                from hms.utils import log_audit_event
                try:
                    log_audit_event('users', uid or 0, 'SESSION_TIMEOUT',
                                    user_id=uid)
                except Exception:
                    pass
                if request.path.startswith(('/q/api/', '/api/')) or request.is_json:
                    return jsonify(error='Session expired. Please sign in again.'), 401
                flash('Your session expired. Please sign in again.', 'info')
                return redirect(url_for('auth.login'))
            session['last_activity'] = now

            # Deactivated users lose access immediately.
            if not getattr(current_user, 'active', True):
                uid = getattr(current_user, 'id', None)
                logout_user()
                session.clear()
                try:
                    from hms.utils import log_audit_event
                    log_audit_event('users', uid or 0, 'SESSION_INVALID',
                                    user_id=uid)
                except Exception:
                    pass
                if request.path.startswith(('/q/api/', '/api/')) or request.is_json:
                    return jsonify(error='Account is disabled.'), 401
                flash('Your account is disabled.', 'error')
                return redirect(url_for('auth.login'))

            # Role-level 2FA policy applies to existing sessions too.
            role = getattr(current_user, 'role', None)
            if role is not None and getattr(role, 'requires_2fa', False) \
                    and not session.get('two_factor_verified'):
                uid = getattr(current_user, 'id', None)
                enabled = False
                try:
                    from sqlalchemy import inspect as sa_inspect
                    from hms.models import UserTwoFactor
                    if sa_inspect(db.engine).has_table('user_two_factor'):
                        record = UserTwoFactor.query.filter_by(user_id=uid).first()
                        enabled = bool(record and record.enabled)
                except Exception:
                    enabled = False
                logout_user()
                session.clear()
                session.permanent = True
                session['2fa_pending_user_id'] = uid
                session['2fa_pending_at'] = now
                session['2fa_setup_required'] = not enabled
                try:
                    from hms.utils import log_audit_event
                    log_audit_event(
                        'users', uid or 0,
                        '2FA_CHALLENGE' if enabled else '2FA_SETUP_REQUIRED',
                        new_values={'reason': 'role_policy'},
                        user_id=uid)
                except Exception:
                    pass
                if request.path.startswith(('/q/api/', '/api/')) or request.is_json:
                    return jsonify(error='Two-factor authentication is required.'), 401
                return redirect(url_for(
                    'auth.two_factor_verify' if enabled
                    else 'auth.two_factor_enroll'))
        return None

    @app.after_request
    def record_token_use(response):
        from flask import g, request
        from hms.extensions import db
        token = g.get('api_token') if hasattr(g, 'get') else None
        if token is None:
            return response
        try:
            if response.status_code < 400:
                from datetime import datetime
                token.last_used_at = datetime.utcnow()
                db.session.commit()
                from hms.utils import log_audit_event
                log_audit_event(
                    'api_tokens', token.id, 'TOKEN_USED',
                    new_values={'path': request.path, 'method': request.method,
                                'status': response.status_code},
                    user_id=token.user_id or token.created_by)
        except Exception:
            try:
                db.session.rollback()
            except Exception:
                pass
        return response


def _auto_migrate(app):
    """Run the QF schema engine unless ``QF_AUTO_MIGRATE=0``."""
    if os.environ.get('QF_AUTO_MIGRATE', '1') == '0':
        return
    from hms.services.qf_schema import auto_migrate

    try:
        result = auto_migrate(db.engine)
    except Exception:
        app.logger.exception(
            'QF schema auto-migration failed; starting with the existing schema')
        return
    if result['applied']:
        app.logger.info('QF schema auto-migration applied %s change(s): %s',
                        result['applied'], result['changes'])


def _register_filters(app):
    @app.template_filter('summarize')
    def summarize_filter(value):
        """Turn clinical JSON into a readable one-line summary."""
        if isinstance(value, dict):
            for key in ('description', 'name', 'label', 'value', 'title'):
                if value.get(key) not in (None, ''):
                    return value[key]
            return ', '.join(f'{key.replace("_", " ")}: {item}'
                             for key, item in value.items()
                             if item not in (None, ''))
        if isinstance(value, (list, tuple)):
            return ', '.join(str(summarize_filter(item)) for item in value
                             if item not in (None, ''))
        return value

    @app.template_filter('short_datetime')
    def short_datetime_filter(value):
        if (isinstance(value, str) and len(value) >= 16
                and value[4:5] == '-' and value[10:11] == 'T'):
            return value.replace('T', ' ')[:16]
        return value

    @app.template_filter('from_json')
    def from_json_filter(value):
        import json
        try:
            return json.loads(value) if value else {}
        except (TypeError, ValueError):
            return {}

    @app.template_filter('nl2br')
    def nl2br_filter(value):
        if not value:
            return value
        from markupsafe import Markup, escape
        return Markup(str(escape(value)).replace('\n', '<br>'))

    @app.template_filter('pprint')
    def pprint_filter(value):
        import json
        try:
            return json.dumps(value, indent=2, default=str)
        except (TypeError, ValueError):
            return str(value)

    @app.template_filter('money')
    def money_filter(value):
        try:
            return f'{float(value):,.2f}'
        except (TypeError, ValueError):
            return value


def _register_blueprints(app):
    from hms.views.auth import auth_bp
    from hms.views.pages import pages_bp

    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(pages_bp, url_prefix='/q')


def _register_system_routes(app):
    @app.route('/builder')
    def builder_redirect():
        # The builder is a standalone application. In production nginx serves
        # /builder directly from it; this redirect is the local-dev fallback.
        return redirect(os.environ.get('BUILDER_URL',
                                       'http://127.0.0.1:5001/builder'))

    @app.context_processor
    def inject_theme():
        return {'theme': 'auto'}

    @app.context_processor
    def inject_app_identity():
        from hms.services.qf_app import load_app_config
        return {'app_config': load_app_config()}

    @app.context_processor
    def inject_qf_ui():
        from hms.services.qf_predicates import evaluate
        return {'qf_predicate': evaluate}

    @app.context_processor
    def inject_navigation():
        from hms.services.qf_app import navigation_for
        return {'navigation': navigation_for(current_user)}

    @app.context_processor
    def inject_patient_context():
        from flask import session
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        patient = None
        patient_id = session.get('patient_context_id')
        if patient_id and Patient is not None:
            try:
                patient = db.session.get(Patient, int(patient_id))
            except Exception:
                patient = None
        return {'patient_context': patient}

    @app.route('/uploads/<path:filename>')
    def uploaded_file(filename):
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

    @app.route('/favicon.ico')
    def favicon():
        return ('', 204)

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith(('/q/api/', '/api/')):
            return jsonify(error='Not found'), 404
        return render_template('pages/error.html', code=404,
                               title='Page not found',
                               message='The page you asked for does not exist or was moved.'), 404

    @app.errorhandler(500)
    def server_error(error):
        try:
            db.session.rollback()
        except Exception:
            pass
        app.logger.exception('Unhandled error on %s', request.path)
        if request.path.startswith(('/q/api/', '/api/')):
            return jsonify(error='The server could not complete the request.'), 500
        return render_template('pages/error.html', code=500,
                               title='Something went wrong',
                               message='The last action could not be completed. '
                                       'Nothing was saved twice; reload the page '
                                       'and try again.'), 500

    @app.route('/health')
    def health():
        from sqlalchemy import text
        try:
            db.session.execute(text('SELECT 1'))
            db.session.remove()
            from hms.services.qf_bend import status as bend_status
            bend = bend_status()
            return jsonify(status='ok', database=db.engine.dialect.name,
                           hospital=app.config.get('HOSPITAL_NAME', 'HealthOS'),
                           bend={'available': bend['available'],
                                 'required': bend['required']})
        except Exception as exc:
            app.logger.exception('Health check failed')
            return jsonify(status='error', error=str(exc)), 503

    # ``/`` and ``/dashboard`` are URL aliases of the generic Qrokflow page
    # endpoint. Reusing the ``pages.page`` view function keeps the dashboard on
    # the QF surface (endpoint ``pages.page``) instead of exposing a legacy
    # feature route, and the default ``key`` makes the alias render
    # ``home.dashboard`` with the query string intact.
    from hms.views.pages import page as qf_page

    for path in ('/', '/dashboard'):
        app.add_url_rule(path, endpoint='pages.page', view_func=qf_page,
                         defaults={'key': 'home.dashboard'})
    # Several rules share ``pages.page``. Werkzeug would otherwise canonicalise
    # ``/q/home.dashboard`` to the shorter ``/`` alias because the same default
    # key matches both; keep each rule's requested URL stable.
    app.url_map.redirect_defaults = False


def ensure_upload_directories(app):
    root = app.config.get('UPLOAD_FOLDER', 'uploads')
    for category in ('image', 'video', 'document', 'spreadsheet',
                     'presentation', 'archive', 'audio', 'other', 'temp'):
        os.makedirs(os.path.join(root, category), exist_ok=True)


@login_manager.user_loader
def load_user(user_id):
    from hms.models import User
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


@login_manager.request_loader
def load_user_from_request(request):
    from flask import g
    principal = g.get('api_token_principal') if hasattr(g, 'get') else None
    if principal is not None:
        return principal
    header = request.headers.get('Authorization')
    if header and header.lower().startswith('bearer '):
        from hms.services import qf_auth
        try:
            return qf_auth.authenticate_bearer(header.split(None, 1)[1].strip())
        except Exception:
            return None
    return None
