from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from hms.models import User
from hms.webforms import LoginForm, UserForm
from hms.extensions import db
from hms.utils import log_audit_event
from datetime import datetime

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_page):
    if next_page and next_page.startswith('/') and not next_page.startswith('//'):
        return next_page
    return url_for('pages.page', key='home.dashboard')


def _complete_login(user, method='password'):
    session.clear()
    login_user(user)
    session.permanent = True
    now = datetime.utcnow()
    session['auth_login_at'] = now.isoformat()
    session['auth_last_seen'] = now.isoformat()
    session['auth_method'] = method
    user.last_login = now
    db.session.commit()
    log_audit_event('users', user.id, 'LOGIN',
                    new_values={'method': method, 'username': user.username},
                    user_id=user.id)
    next_page = request.args.get('next') or session.get('next')
    return redirect(_safe_next(next_page))


def _two_factor_required(user):
    try:
        from hms.services.qf_auth import _get_two_factor
        row = _get_two_factor(user.id)
        if row and row.enabled:
            return True
        # role/tenant policy enforcement
        from hms.services.qf_models import get_model
        AuthPolicies = get_model('AuthPolicies')
        if AuthPolicies is None:
            return False
        tenant = 'default'
        policies = AuthPolicies.query.filter_by(tenant_key=tenant).all()
        required = False
        for p in policies:
            if p.role_id is None and p.require_2fa:
                required = True
            if p.role_id and user.role_id == p.role_id:
                required = bool(p.require_2fa)
        return required
    except Exception:
        db.session.rollback()
        return False


def _verify_two_factor(user, code):
    from hms.services.qf_auth import _get_two_factor, verify_totp, _hash_recovery_code
    code = (code or '').strip()
    if not code:
        return False, 'A two-factor code is required.'
    row = _get_two_factor(user.id)
    if row and row.enabled:
        secret = None
        try:
            from hms.services.qf_auth import _decrypt_secret
            secret = _decrypt_secret(row.secret_encrypted)
        except Exception:
            secret = None
        if secret and verify_totp(secret, code):
            return True, None
        # try recovery code (one-time)
        from hms.services.qf_models import get_model
        Recovery = get_model('UserRecoveryCodes')
        if Recovery is not None:
            rc = Recovery.query.filter_by(user_id=user.id, used_at=None).all()
            code_hash = _hash_recovery_code(code)
            for item in rc:
                if item.code_hash == code_hash:
                    item.used_at = datetime.utcnow()
                    db.session.add(item)
                    db.session.commit()
                    log_audit_event('user_two_factor', row.id, 'RECOVERY_CODE_USED',
                                    new_values={'user_id': user.id, 'summary': 'recovery code used'},
                                    user_id=user.id)
                    return True, None
    return False, 'Invalid two-factor or recovery code.'


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    # User login (local password) with optional 2FA step.
    if current_user.is_authenticated:
        return redirect(url_for('pages.page', key='home.dashboard'))

    form = LoginForm()
    pending_id = session.get('pending_2fa_user_id')
    two_factor_required = bool(pending_id)

    if request.method == 'POST' and pending_id:
        # 2FA verification step
        code = (request.form.get('otp_code') or '').strip()
        user = db.session.get(User, int(pending_id))
        if not user or not user.is_active:
            session.pop('pending_2fa_user_id', None)
            flash('Session expired. Please sign in again.', 'error')
            return redirect(url_for('auth.login'))
        ok, err = _verify_two_factor(user, code)
        if not ok:
            log_audit_event('users', user.id, 'LOGIN_2FA_FAILED',
                            new_values={'username': user.username}, user_id=user.id)
            flash(err or 'Invalid two-factor code.', 'error')
            return render_template('auth/login.html', form=form, two_factor_required=True)
        session.pop('pending_2fa_user_id', None)
        return _complete_login(user, method='password+2fa')

    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()

        if user and user.is_active and check_password_hash(user.password_hash, form.password.data):
            if _two_factor_required(user):
                # Require 2FA before creating authenticated session.
                from hms.services.qf_auth import _get_two_factor
                row = _get_two_factor(user.id)
                if not row or not row.enabled:
                    # Policy requires 2FA but user has none enrolled.
                    log_audit_event('users', user.id, 'LOGIN_2FA_ENROLLMENT_REQUIRED',
                                    new_values={'username': user.username}, user_id=user.id)
                    flash('Two-factor authentication is required for your account. Contact an administrator to enroll 2FA.', 'error')
                    return render_template('auth/login.html', form=form, two_factor_required=False)
                session.clear()
                session['pending_2fa_user_id'] = user.id
                session['pending_2fa_next'] = request.args.get('next')
                flash('Enter your two-factor authentication code to continue.', 'info')
                return render_template('auth/login.html', form=form, two_factor_required=True)
            return _complete_login(user, method='password')
        else:
            flash('Invalid username or password', 'error')
            log_audit_event('users', user.id if user else None, 'LOGIN_FAILED',
                          new_values={'username': form.username.data})

    return render_template('auth/login.html', form=form, two_factor_required=two_factor_required)

@auth_bp.route('/logout')
@login_required
def logout():
    """User logout"""
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    logout_user()
    flash('You have been logged out successfully', 'info')
    return redirect(url_for('auth.login'))

@auth_bp.route('/register', methods=['GET', 'POST'])
@login_required
def register():
    """User registration (admin only)"""
    from hms.utils import has_permission
    
    if not has_permission(current_user, 'manage_users'):
        flash('You do not have permission to register new users', 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    
    form = UserForm()
    
    if form.validate_on_submit():
        # Check if username or email already exists
        existing_user = User.query.filter(
            (User.username == form.username.data) | 
            (User.email == form.email.data)
        ).first()
        
        if existing_user:
            flash('Username or email already exists', 'error')
            return render_template('auth/register.html', form=form)
        
        # Create new user
        user = User(
            username=form.username.data,
            email=form.email.data,
            password_hash=generate_password_hash('password123'),  # Default password
            first_name=form.first_name.data,
            last_name=form.last_name.data,
            employee_id=form.employee_id.data,
            role_id=form.role_id.data,
            active=form.is_active.data
        )
        
        db.session.add(user)
        db.session.commit()
        
        log_audit_event('users', user.id, 'CREATE', 
                      new_values={
                          'username': user.username,
                          'email': user.email,
                          'first_name': user.first_name,
                          'last_name': user.last_name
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
    
    log_audit_event('users', current_user.id, 'PASSWORD_CHANGE', user_id=current_user.id)
    
    flash('Password changed successfully', 'success')
    return redirect(url_for('auth.profile'))


# --- Generic SSO protocol endpoints (infrastructure, not per-screen UI) ---

@auth_bp.route('/sso/<provider_key>/start')
def sso_start(provider_key):
    # Generic OIDC start for a configured provider.
    try:
        from hms.services.qf_auth import sso_start as _sso_start
        next_page = request.args.get('next')
        url = _sso_start(provider_key, redirect_uri=url_for('auth.sso_callback', provider_key=provider_key, _external=True))
        if next_page:
            session['qf_sso_redirect'] = next_page
        return redirect(url)
    except Exception:
        log_audit_event('auth_providers', 0, 'SSO_START_FAILED',
                        new_values={'provider': provider_key, 'summary': 'sso start failed'})
        flash('SSO sign-in could not be started. Contact an administrator.', 'error')
        return redirect(url_for('auth.login'))


@auth_bp.route('/sso/<provider_key>/callback')
def sso_callback(provider_key):
    # Generic OIDC callback for a configured provider.
    try:
        from hms.services.qf_auth import sso_callback as _sso_callback
        user, next_page = _sso_callback(provider_key, request.args)
        return _complete_login(user, method=f'sso:{provider_key}')
    except Exception:
        log_audit_event('auth_providers', 0, 'SSO_CALLBACK_FAILED',
                        new_values={'provider': provider_key, 'summary': 'sso callback failed'})
        flash('SSO sign-in failed. Contact an administrator.', 'error')
        return redirect(url_for('auth.login'))


@auth_bp.route('/ldap/login', methods=['POST'])
def ldap_login():
    # Generic LDAP/AD login endpoint (infrastructure).
    username = (request.form.get('username') or '').strip()
    password = request.form.get('password') or ''
    provider_key = (request.form.get('provider_key') or '').strip()
    if not username or not password or not provider_key:
        flash('Username, password and provider are required.', 'error')
        return redirect(url_for('auth.login'))
    try:
        from hms.services.qf_auth import ldap_authenticate
        user = ldap_authenticate(provider_key, username, password)
        return _complete_login(user, method=f'ldap:{provider_key}')
    except Exception:
        log_audit_event('users', 0, 'LDAP_LOGIN_FAILED',
                        new_values={'username': username, 'provider': provider_key, 'summary': 'ldap login failed'})
        flash('LDAP sign-in failed.', 'error')
        return redirect(url_for('auth.login'))
