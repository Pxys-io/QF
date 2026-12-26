"""Builder-local sign-in against the shared admin user table."""
from __future__ import annotations

from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash

from hms.extensions import db
from hms.models import User
from hms.utils import has_permission, log_audit_event

builder_auth_bp = Blueprint('builder_auth', __name__,
                            url_prefix='/builder/auth')


@builder_auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('builder.dashboard'))
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        user = User.query.filter_by(username=username).first()
        if (user and user.is_active
                and check_password_hash(user.password_hash, password)):
            if not has_permission(user, 'manage_system'):
                flash('This account cannot open the QF Builder.', 'error')
                return render_template('builder/standalone_login.html',
                                       username=username)
            login_user(user)
            user.last_login = datetime.utcnow()
            db.session.commit()
            log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
            next_page = request.args.get('next')
            if (next_page and next_page.startswith('/builder')
                    and not next_page.startswith('//')):
                return redirect(next_page)
            return redirect(url_for('builder.dashboard'))
        log_audit_event('users', user.id if user else None, 'LOGIN_FAILED',
                        new_values={'username': username})
        flash('Invalid username or password.', 'error')
    return render_template('builder/standalone_login.html',
                           username=request.form.get('username', ''))


@builder_auth_bp.route('/logout')
@login_required
def logout():
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    logout_user()
    flash('Signed out of the QF Builder.', 'info')
    return redirect(url_for('builder_auth.login'))
