"""HealthOS application factory (Flask + SQLite + server-rendered HTMX-friendly UI)."""

import logging
import os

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

    if os.environ.get('DATABASE_URL'):
        uri = os.environ['DATABASE_URL']
        if uri.startswith('postgres://'):
            uri = uri.replace('postgres://', 'postgresql://', 1)
        app.config['SQLALCHEMY_DATABASE_URI'] = uri
        if uri.startswith('sqlite'):
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'connect_args': {'timeout': 30}}

    app.secret_key = app.config.get('SECRET_KEY') or 'dev-only-secret'

    # Session hardening (issue #6 / P0.2)
    app.config.setdefault('SESSION_COOKIE_HTTPONLY', True)
    app.config.setdefault('SESSION_COOKIE_SAMESITE', 'Lax')
    # Secure cookies by default in production; allow explicit override for dev.
    if os.environ.get('SESSION_COOKIE_SECURE'):
        app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', '').lower() in ('1','true','yes')
    else:
        app.config.setdefault('SESSION_COOKIE_SECURE', not app.debug)
    # Idle/absolute timeout (minutes)
    app.config.setdefault('SESSION_IDLE_TIMEOUT_MINUTES', int(os.environ.get('SESSION_IDLE_TIMEOUT_MINUTES', '30')))
    app.config.setdefault('SESSION_ABSOLUTE_TIMEOUT_HOURS', int(os.environ.get('SESSION_ABSOLUTE_TIMEOUT_HOURS', '12')))
    from datetime import timedelta
    app.permanent_session_lifetime = timedelta(hours=int(app.config.get('SESSION_ABSOLUTE_TIMEOUT_HOURS', 12)))

    logging.basicConfig(level=logging.INFO)
    app.logger.setLevel(logging.INFO)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    from hms.views.api import api_bp as _api_bp_csrf
    csrf.exempt(_api_bp_csrf)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'
    login_manager.login_message_category = 'info'

    _register_filters(app)
    _register_blueprints(app)
    _register_system_routes(app)

    # i18n / localization context
    @app.before_request
    def _qf_set_locale():
        try:
            from hms.services.qf_i18n import current_locale, set_locale
            set_locale(current_locale(), session_store=False)
        except Exception:
            pass

    @app.before_request
    def _qf_session_timeout():
        # Enforce idle/absolute session timeout for browser sessions.
        try:
            from flask import session
            from flask_login import current_user, logout_user
            if not getattr(current_user, 'is_authenticated', False):
                return None
            now = __import__('datetime').datetime.utcnow()
            login_at = session.get('login_at')
            last_seen = session.get('last_seen_at')
            idle_minutes = int(app.config.get('SESSION_IDLE_TIMEOUT_MINUTES', 30))
            abs_hours = int(app.config.get('SESSION_ABSOLUTE_TIMEOUT_HOURS', 12))
            def _parse(ts):
                if not ts:
                    return None
                try:
                    return __import__('datetime').datetime.fromisoformat(ts)
                except Exception:
                    return None
            login_dt = _parse(login_at)
            seen_dt = _parse(last_seen)
            expired = False
            if login_dt and (now - login_dt).total_seconds() > abs_hours * 3600:
                expired = True
            if seen_dt and (now - seen_dt).total_seconds() > idle_minutes * 60:
                expired = True
            if expired:
                try:
                    from hms.services.qf_auth import audit_auth
                    audit_auth('SESSION_EXPIRED', user_id=getattr(current_user, 'id', None), actor_id=getattr(current_user, 'id', None))
                except Exception:
                    pass
                logout_user()
                session.clear()
                if request.path.startswith(('/api/', '/q/api/')):
                    from flask import jsonify
                    return jsonify(error='Session expired.'), 401
                from flask import redirect, url_for, flash
                flash('Your session expired. Please sign in again.', 'info')
                return redirect(url_for('auth.login'))
            session['last_seen_at'] = now.isoformat()
        except Exception:
            return None
        return None

    @app.before_request
    def _qf_enforce_bearer_token_scope():
        """Fail-closed scope enforcement for DB-backed API tokens.

        A qfpat_ bearer token may only be used on API routes and only when its
        scopes allow the requested path/method. Revoked/expired/invalid tokens
        return 401. Missing scope returns 403.
        """
        auth = request.headers.get('Authorization', '')
        if not auth.lower().startswith('bearer '):
            return None
        raw = auth.split(' ', 1)[1].strip()
        if not raw.startswith('qfpat_'):
            return None
        # Only API surfaces are allowed for personal access tokens.
        path = request.path or '/'
        if not (path.startswith('/api/') or path.startswith('/q/api/')):
            from flask import jsonify
            return jsonify(error='API token is not valid for this endpoint.'), 403
        try:
            from hms.services.qf_auth import authenticate_bearer_token, enforce_bearer_scope
            principal, token = authenticate_bearer_token(raw)
        except Exception:
            principal, token = None, None
        if principal is None or token is None:
            from flask import jsonify
            return jsonify(error='Invalid, expired, or revoked API token.'), 401
        if not enforce_bearer_scope(token, path, request.method):
            from flask import jsonify
            return jsonify(error='API token scope does not allow this request.'), 403
        # Stash for downstream resolve_actor() to avoid double DB lookup.
        try:
            from flask import g
            g.api_bearer_token = token
            g.api_bearer_principal = principal
            g.api_bearer_error = None
        except Exception:
            pass
        return None

    @app.context_processor
    def inject_locale():
        try:
            from hms.services.qf_i18n import (current_locale, is_rtl, translate,
                                             format_date, format_number,
                                             format_money)
            loc = current_locale()
        except Exception:
            loc = 'en'
        rtl = False
        try:
            rtl = bool(is_rtl(loc))
        except Exception:
            rtl = str(loc).split('-')[0].lower() in ('ar', 'he', 'fa', 'ur')
        return {
            'locale': loc,
            'lang': str(loc).split('-')[0],
            'dir': 'rtl' if rtl else 'ltr',
            'is_rtl': rtl,
            'rtl': rtl,
            't': translate,
            'translate': translate,
            '_': translate,
            'format_date': format_date,
            'format_number': format_number,
            'format_money': format_money,
        }

    try:
        from hms.services.qf_i18n import translate, format_date, format_number, format_money
        app.jinja_env.filters.setdefault('t', translate)
        app.jinja_env.filters.setdefault('translate', translate)
        app.jinja_env.filters.setdefault('format_date', format_date)
        app.jinja_env.filters.setdefault('format_number', format_number)
        app.jinja_env.filters.setdefault('format_money', format_money)
    except Exception:
        pass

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
        from hms.services.qf_api import register_api_runtime
        register_api_runtime()

    return app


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
    from hms.views.api import api_bp
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(api_bp, url_prefix='/q/api', name='q_api')
    app.register_blueprint(api_bp, url_prefix='/api/v1', name='api_v1')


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
    return db.session.get(User, int(user_id))
