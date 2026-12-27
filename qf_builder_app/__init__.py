"""Standalone QF visual builder application.

The builder is deliberately separate from the HMS runtime: it authenticates
against the shared admin database, then only registers the builder UI and its
own auth routes. It never serves patient/clinical pages.

Run it with ``python app_builder.py`` (default ``127.0.0.1:5001``). In
production nginx proxies ``/builder`` to this process.
"""
from __future__ import annotations

import logging
import os

from flask import Flask, redirect, url_for

from hms.config import (DevelopmentConfig, ProductionConfig, TestingConfig,
                        config as config_map)
from hms.extensions import csrf, db, login_manager


def create_builder_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__, template_folder='../templates',
                static_folder='../static')

    config_name = config_name or os.environ.get('FLASK_ENV', 'development')
    app.config.from_object(config_map.get(config_name, DevelopmentConfig))
    uri = os.environ.get('DATABASE_URL')
    if uri:
        if uri.startswith('postgres://'):
            uri = uri.replace('postgres://', 'postgresql://', 1)
        app.config['SQLALCHEMY_DATABASE_URI'] = uri
        if uri.startswith('sqlite'):
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
                'connect_args': {'timeout': 30}}
    app.secret_key = app.config.get('SECRET_KEY') or 'dev-only-secret'

    # Keep the builder session isolated from the main application session even
    # though both live on the same host.
    app.config['SESSION_COOKIE_NAME'] = 'qf_builder_session'
    app.config['SESSION_COOKIE_PATH'] = '/builder'
    app.config['REMEMBER_COOKIE_NAME'] = 'qf_builder_remember'
    app.config['REMEMBER_COOKIE_PATH'] = '/builder'

    logging.basicConfig(level=logging.INFO)
    app.logger.setLevel(logging.INFO)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    # Register connector capabilities so imported projects can validate names
    # implemented by the shared runtime (service/domain connectors).
    from hms.services.qf_connectors import load_packs
    with app.app_context():
        load_packs()
    login_manager.login_view = 'builder_auth.login'
    login_manager.login_message = 'Please sign in to use the QF Builder.'
    login_manager.login_message_category = 'info'

    from qf_builder_app.auth import builder_auth_bp
    from hms.views.builder import builder_bp

    app.register_blueprint(builder_auth_bp)
    app.register_blueprint(builder_bp)

    from hms.services.qf_tenancy import (begin_request_tenant,
                                         end_request_tenant,
                                         tenant_branding_context)

    @app.before_request
    def _qf_tenant_before_request():
        begin_request_tenant()

    @app.teardown_request
    def _qf_tenant_teardown_request(exc):
        end_request_tenant(exc)

    @app.context_processor
    def builder_context():
        return {
            'base_template': 'builder/standalone_base.html',
            'app_config': {
                'name': 'QF Builder',
                'short_name': 'QF Builder',
                'icon': 'fas fa-wand-magic-sparkles',
                'tagline': 'Author Qrokflow applications',
            },
            **tenant_branding_context(),
        }

    @app.route('/')
    def index():
        return redirect(url_for('builder.dashboard'))

    @app.route('/health')
    def health():
        return {'status': 'ok', 'service': 'qf-builder'}

    return app
