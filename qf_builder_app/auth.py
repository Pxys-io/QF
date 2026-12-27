"""Builder-local sign-in against the shared admin user table."""
from __future__ import annotations

from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from hms.extensions import db
from hms.utils import has_permission, log_audit_event
from hms.services.qf_tenancy import (authenticate_user,
                                     clear_tenant_session_state,
                                     login_tenant_hint,
                                     requested_login_tenant_slug, tenant_scope)

builder_auth_bp = Blueprint('builder_auth', __name__,
                            url_prefix='/builder/auth')


@builder_auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('builder.dashboard'))
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        hint = login_tenant_hint()
        requested = requested_login_tenant_slug()
        user = None
        if requested is None or hint is not None:
            user = authenticate_user(username, password, hint)
        if (user and user.is_active
                and has_permission(user, 'manage_system')):
            clear_tenant_session_state()
            login_user(user)
            user.last_login = datetime.utcnow()
            db.session.commit()
            log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
            next_page = request.args.get('next')
            if (next_page and next_page.startswith('/builder')
                    and not next_page.startswith('//')):
                return redirect(next_page)
            return redirect(url_for('builder.dashboard'))
        if hint is not None:
            with tenant_scope(hint.id):
                log_audit_event('users', 0, 'LOGIN_FAILED',
                                new_values={'username': username})
        else:
            log_audit_event('users', 0, 'LOGIN_FAILED',
                            new_values={'username': username})
        flash('Invalid username or password.', 'error')
    return render_template('builder/standalone_login.html',
                           username=request.form.get('username', ''))


@builder_auth_bp.route('/logout')
@login_required
def logout():
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    clear_tenant_session_state()
    logout_user()
    flash('Signed out of the QF Builder.', 'info')
    return redirect(url_for('builder_auth.login'))
