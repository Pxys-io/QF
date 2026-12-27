"""Authentication framework routes: local login, 2FA, SSO, tokens and service accounts.

These endpoints are the authentication connector boundary (framework routes),
not application screens.  The administrative UI is the Qrokflow page
``system.auth``; user-facing security policy lives in ``qf/auth.yaml`` and the
database-backed provider/service-account records.  All mutation routes use the
same domain service (:mod:`hms.services.qf_auth`) as the Qrokflow page actions.
"""
from __future__ import annotations

import hmac
import secrets
import time
from datetime import datetime
from urllib.parse import urlsplit

from flask import (Blueprint, current_app, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf.csrf import generate_csrf
from werkzeug.security import check_password_hash, generate_password_hash

from hms.extensions import csrf, db
from hms.models import (ApiToken, AuthProvider, RecoveryCode, Role,
                        ServiceAccount, User, UserAuthIdentity, UserTwoFactor)
from hms.services import qf_auth
from hms.services.qf_auth import AuthError
from hms.utils import has_permission, log_audit_event
from hms.webforms import LoginForm, UserForm

auth_bp = Blueprint('auth', __name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utcnow():
    return datetime.utcnow()


def _payload():
    """Read a JSON body or form payload as a plain mapping."""
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return {key: request.form.get(key) for key in request.form}


def _truthy(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('y', 'yes', 'true', '1', 'on')


def _error(exc: AuthError):
    return jsonify(error=exc.message), exc.code


def _safe_next(value):
    if not value or not isinstance(value, str):
        return None
    if not value.startswith('/') or value.startswith('//'):
        return None
    if '\\' in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc or parsed.path.startswith('//'):
        return None
    return value


def _safe_int(value, minimum=0, maximum=9223372036854775807):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number < minimum or number > maximum:
        return None
    return number


def _wants_json():
    if request.is_json or request.path.startswith('/auth/'):
        best = request.accept_mimetypes.best_match(['application/json', 'text/html'])
        return request.is_json or best == 'application/json'
    return False


def _session_actor():
    """The logged-in human user for session-only auth management routes."""
    if g.get('api_token_principal') is not None:
        return None
    if getattr(current_user, 'is_api_token', False):
        return None
    if not current_user.is_authenticated:
        return None
    return current_user


def _admin_guard():
    actor = _session_actor()
    if actor is None:
        return None, (jsonify(error='Authentication required.'), 401)
    if not qf_auth.is_admin_actor(actor):
        return None, (jsonify(error='Administrator permission is required.'), 403)
    return actor, None


def _csrf_field():
    try:
        return generate_csrf()
    except Exception:
        return ''


def _audit(table, record_id, action, **kwargs):
    try:
        log_audit_event(table, record_id or 0, action, **kwargs)
    except Exception:
        current_app.logger.exception('Audit logging failed for %s', action)


def _start_session(user, method='password'):
    """Rotate the session and establish an authenticated login."""
    if hasattr(session, 'clear'):
        session.clear()
    login_user(user, remember=False)
    session.permanent = True
    now = int(time.time())
    session['auth_login_at'] = now
    session['last_activity'] = now
    session['auth_method'] = method
    session['two_factor_verified'] = str(method).startswith('2fa')
    user.last_login = _utcnow()
    db.session.commit()
    _audit('users', user.id, 'LOGIN', new_values={'method': method},
           user_id=user.id)


def _begin_pending(user, setup_required=False):
    session.clear()
    session.permanent = True
    session['2fa_pending_user_id'] = user.id
    session['2fa_pending_at'] = int(time.time())
    session['2fa_setup_required'] = bool(setup_required)


def _pending_user():
    user_id = _safe_int(session.get('2fa_pending_user_id'), minimum=1)
    if not user_id:
        return None
    pending_at = _safe_int(session.get('2fa_pending_at'))
    if pending_at is None or int(time.time()) - pending_at > 600:
        session.pop('2fa_pending_user_id', None)
        session.pop('2fa_pending_at', None)
        session.pop('2fa_setup_required', None)
        return None
    return db.session.get(User, user_id)


def _two_factor_record(user):
    if user is None:
        return None
    from sqlalchemy import inspect as sa_inspect
    # Vertical projects may omit the optional enterprise-auth tables. Detect
    # that explicitly instead of catching query errors (which would make a
    # broken 2FA table fail open).
    if not sa_inspect(db.engine).has_table('user_two_factor'):
        return None
    return UserTwoFactor.query.filter_by(user_id=user.id).first()


def _two_factor_enabled(user):
    record = _two_factor_record(user)
    return bool(record and record.enabled and record.secret_encrypted)


def _role_requires_2fa(user):
    role = getattr(user, 'role', None)
    return bool(role and getattr(role, 'requires_2fa', False))


def _verify_second_factor(user, code, mark_used=True):
    """Verify a TOTP or one-time recovery code for an enrolled user."""
    code = (code or '').strip()
    if not code:
        return False
    record = _two_factor_record(user)
    if record is None or not record.enabled or not record.secret_encrypted:
        return False
    try:
        secret = qf_auth.decrypt_secret(record.secret_encrypted)
    except Exception:
        secret = ''
    replay_window = False
    if record.last_used_at is not None:
        try:
            elapsed = (_utcnow() - record.last_used_at).total_seconds()
            replay_window = 0 <= elapsed < 30
        except Exception:
            replay_window = False
    if secret and not replay_window and qf_auth.verify_totp(secret, code):
        if mark_used:
            record.last_used_at = _utcnow()
            db.session.flush()
            _audit('user_two_factor', user.id, 'TWO_FACTOR_VERIFIED',
                   new_values={'method': 'totp'}, user_id=user.id)
        return True
    if qf_auth.consume_recovery_code(user, code):
        if mark_used:
            record.last_used_at = _utcnow()
            db.session.flush()
            _audit('user_two_factor', user.id, 'TWO_FACTOR_VERIFIED',
                   new_values={'method': 'recovery_code'}, user_id=user.id)
        return True
    return False


def _finish_sso_login(user, provider, linked=False, provisioned=False):
    next_url = _safe_next(session.get('sso_next'))
    if _two_factor_enabled(user):
        _begin_pending(user, setup_required=False)
        if next_url:
            session['sso_next'] = next_url
        _audit('users', user.id, '2FA_CHALLENGE',
               new_values={'method': f'sso:{provider.slug}'}, user_id=user.id)
        return redirect(url_for('auth.two_factor_verify'))
    if _role_requires_2fa(user):
        _begin_pending(user, setup_required=True)
        if next_url:
            session['sso_next'] = next_url
        _audit('users', user.id, '2FA_SETUP_REQUIRED',
               new_values={'method': f'sso:{provider.slug}'}, user_id=user.id)
        return redirect(url_for('auth.two_factor_enroll'))
    session.pop('sso_next', None)
    _start_session(user, method=f'sso:{provider.slug}')
    return redirect(next_url or url_for('pages.page', key='home.dashboard'))


# ---------------------------------------------------------------------------
# Local login / logout / registration / profile
# ---------------------------------------------------------------------------

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """User login (local password, then 2FA challenge when enrolled/required)."""
    if current_user.is_authenticated:
        return redirect(url_for('pages.page', key='home.dashboard'))

    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user and user.active and check_password_hash(user.password_hash, form.password.data):
            next_url = _safe_next(request.args.get('next'))
            if _two_factor_enabled(user):
                _begin_pending(user, setup_required=False)
                if next_url:
                    session['sso_next'] = next_url
                _audit('users', user.id, '2FA_CHALLENGE',
                       new_values={'method': 'password'}, user_id=user.id)
                if _wants_json() or request.is_json:
                    return jsonify({'two_factor_required': True,
                                    'next': url_for('auth.two_factor_verify'),
                                    'csrf_token': _csrf_field()})
                return redirect(url_for('auth.two_factor_verify'))
            if _role_requires_2fa(user):
                _begin_pending(user, setup_required=True)
                if next_url:
                    session['sso_next'] = next_url
                _audit('users', user.id, '2FA_SETUP_REQUIRED',
                       new_values={'method': 'password'}, user_id=user.id)
                if _wants_json() or request.is_json:
                    return jsonify({'two_factor_setup_required': True,
                                    'next': url_for('auth.two_factor_enroll'),
                                    'csrf_token': _csrf_field()})
                return redirect(url_for('auth.two_factor_enroll'))
            _start_session(user, method='password')
            if next_url:
                return redirect(next_url)
            return redirect(url_for('pages.page', key='home.dashboard'))
        flash('Invalid username or password', 'error')
        _audit('users', user.id if user else 0, 'LOGIN_FAILED',
               new_values={'username': form.username.data},
               user_id=user.id if user else None)

    return render_template('auth/login.html', form=form)


@auth_bp.route('/logout')
@login_required
def logout():
    """User logout"""
    _audit('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    logout_user()
    session.clear()
    flash('You have been logged out successfully', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/register', methods=['GET', 'POST'])
@login_required
def register():
    """User registration (admin only)"""
    if not has_permission(current_user, 'manage_users'):
        flash('You do not have permission to register new users', 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))

    form = UserForm()

    if form.validate_on_submit():
        existing_user = User.query.filter(
            (User.username == form.username.data) |
            (User.email == form.email.data)
        ).first()

        if existing_user:
            flash('Username or email already exists', 'error')
            return render_template('auth/register.html', form=form)

        user = User(
            username=form.username.data,
            email=form.email.data,
            password_hash=generate_password_hash('password123'),
            first_name=form.first_name.data,
            last_name=form.last_name.data,
            employee_id=form.employee_id.data,
            role_id=form.role_id.data,
            active=form.is_active.data
        )

        db.session.add(user)
        db.session.commit()

        _audit('users', user.id, 'CREATE',
               new_values={
                   'username': user.username,
                   'email': user.email,
                   'first_name': user.first_name,
                   'last_name': user.last_name,
               }, user_id=current_user.id)

        flash(f'User {user.username} created successfully. Default password: password123', 'success')
        return redirect(url_for('pages.page', key='staff.directory'))

    return render_template('auth/register.html', form=form)


@auth_bp.route('/profile')
@login_required
def profile():
    """User profile page"""
    return render_template('auth/profile.html', user=current_user)


@auth_bp.route('/change_password', methods=['POST'])
@login_required
def change_password():
    """Change user password"""
    current_password = request.form.get('current_password')
    new_password = request.form.get('new_password')
    confirm_password = request.form.get('confirm_password')

    if not all([current_password, new_password, confirm_password]):
        flash('All password fields are required', 'error')
        return redirect(url_for('auth.profile'))

    if not check_password_hash(current_user.password_hash, current_password):
        flash('Current password is incorrect', 'error')
        return redirect(url_for('auth.profile'))

    if new_password != confirm_password:
        flash('New passwords do not match', 'error')
        return redirect(url_for('auth.profile'))

    if len(new_password) < 6:
        flash('Password must be at least 6 characters long', 'error')
        return redirect(url_for('auth.profile'))

    current_user.password_hash = generate_password_hash(new_password)
    db.session.commit()

    _audit('users', current_user.id, 'PASSWORD_CHANGE', user_id=current_user.id)

    flash('Password changed successfully', 'success')
    return redirect(url_for('auth.profile'))


# ---------------------------------------------------------------------------
# Two-factor authentication
# ---------------------------------------------------------------------------

@auth_bp.route('/2fa/verify', methods=['GET', 'POST'])
def two_factor_verify():
    """Complete login for a user enrolled in TOTP/recovery-code 2FA."""
    user = _pending_user()
    if user is None or session.get('2fa_setup_required'):
        if _wants_json() or request.is_json:
            return jsonify(error='No pending two-factor challenge.'), 400
        flash('Sign in with your username and password first.', 'info')
        return redirect(url_for('auth.login'))

    if request.method == 'GET':
        if _wants_json() or request.is_json:
            return jsonify({'two_factor_required': True,
                            'username': user.username,
                            'csrf_token': _csrf_field()})
        return render_template('auth/login.html', form=None,
                               two_factor_verify=True,
                               pending_username=user.username)

    data = request.get_json(silent=True) or request.form
    code = data.get('code') or data.get('totp') or data.get('recovery_code')
    if not code:
        if _wants_json() or request.is_json:
            return jsonify(error='Enter your authentication code.'), 400
        return render_template('auth/login.html', form=None,
                               two_factor_verify=True,
                               pending_username=user.username,
                               two_factor_error='Enter your authentication code.')

    if _verify_second_factor(user, code):
        next_url = _safe_next(session.get('sso_next'))
        session.pop('sso_next', None)
        _start_session(user, method='2fa')
        if _wants_json() or request.is_json:
            return jsonify({'ok': True, 'user_id': user.id,
                            'csrf_token': _csrf_field()})
        return redirect(next_url or url_for('pages.page', key='home.dashboard'))

    _audit('users', user.id, '2FA_FAILED', user_id=user.id)
    if _wants_json() or request.is_json:
        return jsonify(error='Invalid or already-used authentication code.'), 401
    return render_template('auth/login.html', form=None,
                           two_factor_verify=True,
                           pending_username=user.username,
                           two_factor_error='Invalid or already-used authentication code.')


@auth_bp.route('/2fa/enroll', methods=['GET', 'POST'])
def two_factor_enroll():
    """TOTP enrollment. Secrets and recovery codes require password re-auth."""
    pending_setup = bool(session.get('2fa_pending_user_id')
                         and session.get('2fa_setup_required'))
    user = _pending_user() if pending_setup else _session_actor()
    if user is None:
        if _wants_json() or request.is_json:
            return jsonify(error='Authentication required.'), 401
        flash('Sign in to enroll two-factor authentication.', 'info')
        return redirect(url_for('auth.login'))

    record = _two_factor_record(user)
    enabled = bool(record and record.enabled)

    if request.method == 'GET':
        if _wants_json() or request.is_json:
            # Never expose the TOTP secret or recovery codes on GET.
            return jsonify({'enabled': enabled,
                            'required': _role_requires_2fa(user),
                            'requires_password_confirmation': True,
                            'csrf_token': _csrf_field()})
        if enabled:
            flash('Two-factor authentication is already enabled.', 'info')
            return redirect(url_for('auth.profile'))
        return render_template('auth/login.html', form=None,
                               two_factor_enroll=True,
                               two_factor_stage='start')

    data = request.get_json(silent=True) or request.form
    password = data.get('password') or data.get('current_password') or ''
    if not password or not check_password_hash(user.password_hash, password):
        _audit('users', user.id, '2FA_REAUTH_FAILED', user_id=user.id)
        if _wants_json() or request.is_json:
            return jsonify(error='Password confirmation is required to manage two-factor authentication.'), 403
        return render_template('auth/login.html', form=None,
                               two_factor_enroll=True,
                               two_factor_stage='start',
                               two_factor_error='Password confirmation is required.')

    action = (data.get('action') or '').strip().lower()
    code = (data.get('code') or data.get('totp') or '').strip()

    if action == 'confirm' or code:
        if record is None or not record.secret_encrypted:
            if _wants_json() or request.is_json:
                return jsonify(error='Start enrollment before confirming a code.'), 400
            return render_template('auth/login.html', form=None,
                                   two_factor_enroll=True,
                                   two_factor_stage='start',
                                   two_factor_error='Start enrollment first.')
        try:
            secret = qf_auth.decrypt_secret(record.secret_encrypted)
        except Exception:
            secret = ''
        if not secret or not qf_auth.verify_totp(secret, code):
            if _wants_json() or request.is_json:
                return jsonify(error='Invalid authentication code.'), 400
            return render_template('auth/login.html', form=None,
                                   two_factor_enroll=True,
                                   two_factor_stage='confirm',
                                   enrollment_secret=secret,
                                   enrollment_uri=qf_auth.totp_uri(
                                       secret, user.email or user.username,
                                       _issuer_name()),
                                   two_factor_error='Invalid authentication code.')
        # Confirm enablement and issue one-time recovery codes.
        record.enabled = True
        record.confirmed_at = _utcnow()
        db.session.flush()
        codes = qf_auth.generate_recovery_codes()
        RecoveryCode.query.filter_by(user_id=user.id).delete(
            synchronize_session=False)
        for plain in codes:
            db.session.add(RecoveryCode(
                user_id=user.id,
                code_hash=qf_auth.hash_recovery_code(plain)))
        db.session.flush()
        _audit('user_two_factor', user.id, 'TWO_FACTOR_ENROLLED',
               new_values={'method': 'totp'}, user_id=user.id)
        if pending_setup:
            session.pop('sso_next', None)
            _start_session(user, method='2fa_enroll')
        else:
            db.session.commit()
        if _wants_json() or request.is_json:
            return jsonify({'enabled': True,
                            'recovery_codes': codes,
                            'message': 'Two-factor authentication enabled. Store these recovery codes now; they will not be shown again.',
                            'csrf_token': _csrf_field()})
        return render_template('auth/login.html', form=None,
                               two_factor_recovery=True,
                               recovery_codes=codes,
                               pending_username=user.username)

    if enabled:
        if _wants_json() or request.is_json:
            return jsonify(error='Two-factor authentication is already enabled. Ask an administrator to reset it.'), 409
        flash('Two-factor authentication is already enabled.', 'error')
        return redirect(url_for('auth.profile'))

    secret = qf_auth.generate_totp_secret()
    if record is None:
        record = UserTwoFactor(user_id=user.id)
        db.session.add(record)
    record.secret_encrypted = qf_auth.encrypt_secret(secret)
    record.enabled = False
    record.confirmed_at = None
    db.session.flush()
    _audit('user_two_factor', user.id, 'TWO_FACTOR_ENROLLMENT_STARTED',
           user_id=user.id)
    db.session.commit()
    uri = qf_auth.totp_uri(secret, user.email or user.username, _issuer_name())
    if _wants_json() or request.is_json:
        return jsonify({'secret': secret,
                        'otpauth_uri': uri,
                        'stage': 'confirm',
                        'message': 'Scan the secret with your authenticator, then POST action=confirm with a code.',
                        'csrf_token': _csrf_field()})
    return render_template('auth/login.html', form=None,
                           two_factor_enroll=True,
                           two_factor_stage='confirm',
                           enrollment_secret=secret,
                           enrollment_uri=uri)


def _issuer_name():
    try:
        from hms.services.qf_app import load_app_config
        app_config = load_app_config()
        return str(app_config.get('name') or current_app.config.get('HOSPITAL_NAME') or 'HealthOS')
    except Exception:
        return str(current_app.config.get('HOSPITAL_NAME') or 'HealthOS')


def _admin_reset_two_factor(user, action_label='TWO_FACTOR_RESET'):
    UserTwoFactor.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    RecoveryCode.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    db.session.flush()
    _audit('user_two_factor', user.id, action_label,
           new_values={'user_id': user.id}, user_id=current_user.id)
    db.session.commit()
    return jsonify({'ok': True,
                    'user_id': user.id,
                    'message': f'Two-factor authentication reset for {user.username}.'})


def _disable_two_factor_route(action_label):
    actor, error = _admin_guard()
    if error:
        return error
    data = request.get_json(silent=True) or request.form
    target_id = _safe_int(data.get('user_id') or actor.id, minimum=1)
    target = db.session.get(User, target_id) if target_id is not None else None
    if target is None:
        return jsonify(error='User not found.'), 404
    # Administrators may reset any account; self-service disable without
    # administrator permission is explicitly refused above.
    return _admin_reset_two_factor(target, action_label)


@auth_bp.route('/2fa/disable', methods=['POST'])
def two_factor_disable():
    return _disable_two_factor_route('TWO_FACTOR_DISABLED')


@auth_bp.route('/2fa/reset', methods=['POST'])
def two_factor_reset():
    return _disable_two_factor_route('TWO_FACTOR_RESET')


@auth_bp.route('/users/<int:user_id>/2fa/reset', methods=['POST'])
def two_factor_reset_user(user_id):
    actor, error = _admin_guard()
    if error:
        return error
    parsed = _safe_int(user_id, minimum=1)
    target = db.session.get(User, parsed) if parsed is not None else None
    if target is None:
        return jsonify(error='User not found.'), 404
    return _admin_reset_two_factor(target, 'TWO_FACTOR_RESET')


# ---------------------------------------------------------------------------
# Personal access tokens and service accounts
# ---------------------------------------------------------------------------

@auth_bp.route('/tokens', methods=['GET', 'POST'])
def tokens():
    actor = _session_actor()
    if actor is None:
        return jsonify(error='Authentication required.'), 401
    if request.method == 'GET':
        include_all = qf_auth.is_admin_actor(actor) and request.args.get('all', '1') != '0'
        rows = qf_auth.list_tokens(actor, include_all=include_all)
        return jsonify({'tokens': rows, 'items': rows,
                        'csrf_token': _csrf_field()})
    try:
        result = qf_auth.mint_token(actor, _payload())
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify({**result, 'token': result.get('token'),
                    'api_token': result,
                    'csrf_token': _csrf_field()}), 201


@auth_bp.route('/tokens/<int:token_id>/revoke', methods=['POST'])
def token_revoke(token_id):
    actor = _session_actor()
    if actor is None:
        return jsonify(error='Authentication required.'), 401
    try:
        result = qf_auth.revoke_token(actor, token_id)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify({**result, 'csrf_token': _csrf_field()})


@auth_bp.route('/tokens/<int:token_id>', methods=['DELETE'])
def token_delete(token_id):
    actor = _session_actor()
    if actor is None:
        return jsonify(error='Authentication required.'), 401
    try:
        result = qf_auth.revoke_token(actor, token_id)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify({**result, 'csrf_token': _csrf_field()})


@auth_bp.route('/tokens/revoke', methods=['POST'])
def token_revoke_form():
    actor = _session_actor()
    if actor is None:
        return jsonify(error='Authentication required.'), 401
    data = _payload()
    try:
        token_id = int(data.get('token_id') or data.get('id'))
    except (TypeError, ValueError):
        return jsonify(error='Token is required.'), 400
    try:
        result = qf_auth.revoke_token(actor, token_id)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify({**result, 'csrf_token': _csrf_field()})


def _service_account_view(account):
    return {
        'id': account.id,
        'name': account.name,
        'slug': account.slug,
        'description': account.description or '',
        'role_id': account.role_id,
        'role': account.role.name if account.role else None,
        'active': bool(account.active),
        'created_by': account.created_by,
        'created_at': account.created_at.isoformat() if account.created_at else None,
        'updated_at': account.updated_at.isoformat() if account.updated_at else None,
    }


def _find_service_account(ref):
    parsed = _safe_int(ref, minimum=1)
    if parsed is not None:
        account = db.session.get(ServiceAccount, parsed)
        if account is not None:
            return account
        if isinstance(ref, int) or str(ref).strip().isdigit():
            return None
    return ServiceAccount.query.filter_by(slug=str(ref)).first()


def _save_service_account(account, data, actor):
    import re

    is_new = account is None
    default_name = ''
    if account is not None:
        default_name = account.name or ''
    name = str(data.get('name') or default_name).strip()
    slug = str(data.get('slug') or data.get('key')
               or (account.slug if account else '') or '').strip().lower()
    if not name or not slug:
        raise AuthError('Name and slug are required.', 400)
    if not re.fullmatch(r'[a-z][a-z0-9_-]{1,60}', slug):
        raise AuthError('Slug must start with a letter and use lower-case letters, digits, dashes or underscores.', 400)
    conflict = ServiceAccount.query.filter_by(slug=slug).first()
    if conflict is not None and (account is None or conflict.id != account.id):
        raise AuthError('A service account with this slug already exists.', 400)
    role_value = data.get('role_id') if data.get('role_id') not in (None, '') \
        else (account.role_id if account else None)
    try:
        role = db.session.get(Role, int(role_value))
    except (TypeError, ValueError):
        role = None
    if role is None:
        raise AuthError('A valid role is required.', 400)
    active = data.get('active', data.get('is_active'))
    if active is None:
        active_value = bool(account.active) if account is not None else True
    else:
        active_value = _truthy(active)
    if account is None:
        account = ServiceAccount(created_by=actor.id)
        db.session.add(account)
    account.name = name
    account.slug = slug
    account.role_id = role.id
    if 'description' in data:
        account.description = data.get('description') or None
    account.active = active_value
    db.session.flush()
    _audit('service_accounts', account.id,
           'CREATE' if is_new else 'UPDATE',
           new_values={'name': account.name, 'slug': account.slug,
                       'role_id': account.role_id, 'active': account.active},
           user_id=actor.id)
    db.session.commit()
    return account


@auth_bp.route('/service-accounts', methods=['GET', 'POST'])
def service_accounts():
    actor, error = _admin_guard()
    if error:
        return error
    if request.method == 'GET':
        rows = [_service_account_view(item)
                for item in ServiceAccount.query.order_by(ServiceAccount.name).all()]
        return jsonify({'service_accounts': rows, 'items': rows,
                        'csrf_token': _csrf_field()})
    data = _payload()
    account = None
    if data.get('service_account_id') not in (None, ''):
        account = _find_service_account(data.get('service_account_id'))
        if account is None:
            return jsonify(error='Service account not found.'), 404
    try:
        is_new = account is None
        account = _save_service_account(account, data, actor)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    view = _service_account_view(account)
    return jsonify({**view, 'service_account': view,
                    'csrf_token': _csrf_field()}), 201 if is_new else 200


@auth_bp.route('/service-accounts/<string:ref>', methods=['GET', 'PUT', 'PATCH', 'POST', 'DELETE'])
def service_account_item(ref):
    actor, error = _admin_guard()
    if error:
        return error
    account = _find_service_account(ref)
    if account is None:
        return jsonify(error='Service account not found.'), 404
    if request.method == 'GET':
        view = _service_account_view(account)
        return jsonify({**view, 'service_account': view,
                        'csrf_token': _csrf_field()})
    if request.method == 'DELETE':
        account.active = False
        db.session.flush()
        _audit('service_accounts', account.id, 'DISABLE',
               new_values={'active': False}, user_id=actor.id)
        db.session.commit()
        view = _service_account_view(account)
        return jsonify({**view, 'service_account': view,
                        'message': 'Service account disabled.',
                        'csrf_token': _csrf_field()})
    try:
        account = _save_service_account(account, _payload(), actor)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    view = _service_account_view(account)
    return jsonify({**view, 'service_account': view,
                    'csrf_token': _csrf_field()})


# ---------------------------------------------------------------------------
# Authentication providers (admin configuration + SSO login)
# ---------------------------------------------------------------------------

@auth_bp.route('/providers', methods=['GET', 'POST'])
def providers():
    actor, error = _admin_guard()
    if error:
        return error
    if request.method == 'GET':
        rows = [qf_auth.serialize_provider(item)
                for item in AuthProvider.query.order_by(AuthProvider.name).all()]
        return jsonify({'providers': rows, 'items': rows,
                        'csrf_token': _csrf_field()})
    data = _payload()
    provider = None
    if data.get('provider_id') not in (None, ''):
        provider = qf_auth.find_provider(data.get('provider_id'))
        if provider is None:
            return jsonify(error='Authentication provider not found.'), 404
    try:
        is_new = provider is None
        provider = qf_auth.save_provider(actor, data, provider=provider)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    view = qf_auth.serialize_provider(provider)
    return jsonify({**view, 'provider': view,
                    'csrf_token': _csrf_field()}), 201 if is_new else 200


@auth_bp.route('/providers/<string:ref>', methods=['GET', 'PUT', 'PATCH', 'POST', 'DELETE'])
def provider_item(ref):
    actor, error = _admin_guard()
    if error:
        return error
    provider = qf_auth.find_provider(ref)
    if provider is None:
        return jsonify(error='Authentication provider not found.'), 404
    if request.method == 'GET':
        view = qf_auth.serialize_provider(provider)
        return jsonify({**view, 'provider': view,
                        'csrf_token': _csrf_field()})
    if request.method == 'DELETE':
        if UserAuthIdentity.query.filter_by(provider_id=provider.id).first():
            provider.enabled = False
            db.session.flush()
            _audit('auth_providers', provider.id, 'UPDATE',
                   new_values={'enabled': False}, user_id=actor.id)
            db.session.commit()
            view = qf_auth.serialize_provider(provider)
            return jsonify({**view, 'provider': view,
                            'message': 'Provider has linked identities; it was disabled instead of deleted.',
                            'csrf_token': _csrf_field()})
        provider_id, slug = provider.id, provider.slug
        db.session.delete(provider)
        db.session.flush()
        _audit('auth_providers', provider_id, 'DELETE',
               new_values={'slug': slug}, user_id=actor.id)
        db.session.commit()
        return jsonify({'ok': True, 'message': 'Authentication provider deleted.',
                        'csrf_token': _csrf_field()})
    try:
        provider = qf_auth.save_provider(actor, _payload(), provider=provider)
    except AuthError as exc:
        db.session.rollback()
        return _error(exc)
    view = qf_auth.serialize_provider(provider)
    return jsonify({**view, 'provider': view,
                    'csrf_token': _csrf_field()})


@auth_bp.route('/providers/<string:ref>/test', methods=['POST'])
def provider_test(ref):
    actor, error = _admin_guard()
    if error:
        return error
    provider = qf_auth.find_provider(ref)
    if provider is None:
        return jsonify(error='Authentication provider not found.'), 404
    result = qf_auth.test_provider(provider, actor)
    db.session.commit()
    payload = {**result, 'provider_id': provider.id,
               'csrf_token': _csrf_field()}
    return jsonify(payload), 200 if result.get('ok') else 400


def _provider_login_redirect(provider):
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    request_id = f'qf-{secrets.token_hex(12)}'
    acs_url = url_for('auth.provider_callback', ref=provider.slug, _external=True)
    next_url = _safe_next(request.args.get('next'))
    session['sso_flow'] = {
        'provider_id': provider.id,
        'slug': provider.slug,
        'state': state,
        'nonce': nonce,
        'request_id': request_id,
        'next': next_url,
        'started_at': int(time.time()),
    }
    if provider.provider_type == 'saml':
        return qf_auth.saml_authn_request(provider, request_id, acs_url,
                                          relay_state=state)
    return qf_auth.build_authorize_url(provider, acs_url, state, nonce)


@auth_bp.route('/providers/<string:ref>/login', methods=['GET', 'POST'])
def provider_login(ref):
    provider = qf_auth.find_provider(ref)
    if provider is None or not provider.enabled:
        return jsonify(error='Authentication provider not found or disabled.'), 404
    if provider.provider_type == 'local':
        return jsonify(error='Use the local login form for this provider.'), 400
    if provider.provider_type == 'ldap':
        if request.method != 'POST':
            return jsonify({'provider': qf_auth.serialize_provider(provider),
                            'method': 'POST',
                            'csrf_token': _csrf_field()}), 200
        data = _payload()
        try:
            claims = qf_auth.ldap_authenticate(
                provider, data.get('username') or data.get('email') or '',
                data.get('password') or '')
            result = qf_auth.resolve_sso_user(provider, claims)
        except AuthError as exc:
            db.session.rollback()
            _audit('auth_providers', provider.id, 'SSO_LOGIN_DENIED',
                   new_values={'provider': provider.slug}, user_id=None)
            return _error(exc)
        return _finish_sso_login(result['user'], provider,
                                 linked=result['linked'],
                                 provisioned=result['provisioned'])
    if request.method == 'POST':
        return jsonify(error='Use GET to start this SSO flow.'), 405
    try:
        url = _provider_login_redirect(provider)
    except AuthError as exc:
        return _error(exc)
    return redirect(url)


@auth_bp.route('/providers/<string:ref>/callback', methods=['GET', 'POST'])
@csrf.exempt
def provider_callback(ref):
    provider = qf_auth.find_provider(ref)
    if provider is None or not provider.enabled:
        return jsonify(error='Authentication provider not found or disabled.'), 404
    flow = session.get('sso_flow') or {}
    started_at = _safe_int(flow.get('started_at') if isinstance(flow, dict) else None)
    if (not isinstance(flow, dict) or flow.get('provider_id') != provider.id
            or started_at is None or int(time.time()) - started_at > 600):
        session.pop('sso_flow', None)
        _audit('auth_providers', provider.id, 'SSO_LOGIN_DENIED',
               new_values={'provider': provider.slug, 'reason': 'missing_state'},
               user_id=None)
        return jsonify(error='SSO session is missing or expired.'), 400

    def _fail(message, code=400):
        session.pop('sso_flow', None)
        _audit('auth_providers', provider.id, 'SSO_LOGIN_DENIED',
               new_values={'provider': provider.slug}, user_id=None)
        return jsonify(error=message), code

    if provider.provider_type in ('oidc', 'oauth2'):
        state = request.args.get('state') or request.form.get('state') or ''
        if not flow.get('state') or not hmac.compare_digest(str(state), str(flow['state'])):
            return _fail('Invalid or missing SSO state.', 400)
        if request.args.get('error'):
            return _fail('Identity provider refused the login request.', 401)
        code = request.args.get('code') or ''
        if not code:
            return _fail('Authorization code is missing.', 400)
        redirect_uri = url_for('auth.provider_callback', ref=provider.slug,
                               _external=True)
        try:
            claims = qf_auth.oidc_claims(provider, code, redirect_uri,
                                         nonce=flow.get('nonce'))
            result = qf_auth.resolve_sso_user(provider, claims)
        except AuthError as exc:
            db.session.rollback()
            return _fail(exc.message, exc.code)
        session.pop('sso_flow', None)
        if flow.get('next'):
            session['sso_next'] = flow['next']
        response = _finish_sso_login(result['user'], provider,
                                     linked=result['linked'],
                                     provisioned=result['provisioned'])
        if request.args.get('format') == 'json':
            return jsonify({'ok': True, 'user_id': result['user'].id,
                            'linked': result['linked'],
                            'provisioned': result['provisioned']})
        return response

    if provider.provider_type == 'saml':
        saml_response = request.form.get('SAMLResponse') or request.values.get('SAMLResponse')
        relay_state = request.form.get('RelayState') or request.args.get('RelayState') or ''
        expected_relay = str(flow.get('state') or '')
        request_relay = str(flow.get('request_id') or '')
        if expected_relay:
            if not relay_state:
                return _fail('SAML RelayState is missing.', 400)
            if not (hmac.compare_digest(str(relay_state), expected_relay)
                    or (request_relay and hmac.compare_digest(
                        str(relay_state), request_relay))):
                return _fail('Invalid SAML RelayState.', 400)
        if not saml_response:
            return _fail('SAML response is missing.', 400)
        acs_url = url_for('auth.provider_callback', ref=provider.slug,
                          _external=True)
        try:
            claims = qf_auth.saml_parse_response(
                provider, saml_response, request_id=flow.get('request_id'),
                acs_url=acs_url)
            result = qf_auth.resolve_sso_user(provider, claims)
        except AuthError as exc:
            db.session.rollback()
            return _fail(exc.message, exc.code)
        session.pop('sso_flow', None)
        if flow.get('next'):
            session['sso_next'] = flow['next']
        return _finish_sso_login(result['user'], provider,
                                 linked=result['linked'],
                                 provisioned=result['provisioned'])

    return jsonify(error='This provider does not support an SSO callback.'), 400


# ---------------------------------------------------------------------------
# Introspection helpers
# ---------------------------------------------------------------------------

@auth_bp.route('/csrf', methods=['GET'])
def csrf_token():
    return jsonify({'csrf_token': _csrf_field()})


@auth_bp.route('/me', methods=['GET'])
def me():
    principal = g.get('api_token_principal')
    if principal is not None:
        role = getattr(principal, 'role', None)
        return jsonify({
            'kind': 'api_token',
            'token_id': principal.token.id,
            'user_id': principal.token.user_id,
            'service_account_id': principal.token.service_account_id,
            'role': role.name if role else None,
            'scopes': qf_auth.parse_scopes(principal.token.scopes),
        })
    if _session_actor() is None:
        return jsonify(error='Authentication required.'), 401
    role = getattr(current_user, 'role', None)
    return jsonify({
        'kind': 'session',
        'user_id': current_user.id,
        'username': current_user.username,
        'role': role.name if role else None,
        'requires_2fa': bool(role and getattr(role, 'requires_2fa', False)),
    })
