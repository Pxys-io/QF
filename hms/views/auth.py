from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from hms.models import User
from hms.webforms import LoginForm, UserForm
from hms.extensions import db
from hms.utils import log_audit_event
from datetime import datetime

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_url: str | None) -> str | None:
    if next_url and next_url.startswith('/') and not next_url.startswith('//'):
        return next_url
    return None


def _audit_auth_event(event, *, user_id=None, actor_id=None, details=None):
    try:
        from hms.services.qf_auth import audit_auth
        audit_auth(event, user_id=user_id, actor_id=actor_id, details=details)
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass


def _complete_login(user, next_page=None):
    # Session hardening: rotate session on privilege-bearing login.
    session.clear()
    login_user(user)
    session.permanent = True
    session['login_at'] = datetime.utcnow().isoformat()
    session['last_seen_at'] = datetime.utcnow().isoformat()
    session['auth_method'] = session.get('auth_method') or 'local_password'
    user.last_login = datetime.utcnow()
    db.session.commit()
    log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
    _audit_auth_event('LOGIN_SUCCESS', user_id=user.id, actor_id=user.id,
                      details={'username': user.username, 'method': session.get('auth_method')})
    target = _safe_next(next_page) or url_for('pages.page', key='home.dashboard')
    return redirect(target)


def _pending_2fa_user():
    uid = session.get('pending_2fa_user_id')
    if not uid:
        return None
    try:
        return db.session.get(User, int(uid))
    except Exception:
        return None


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """User login (local password + optional 2FA challenge)."""
    if current_user.is_authenticated:
        return redirect(url_for('pages.page', key='home.dashboard'))

    form = LoginForm()
    if request.args.get('restart') == '1':
        session.pop('pending_2fa_user_id', None)
        session.pop('pending_2fa_next', None)
        session.pop('pending_2fa_started_at', None)
    pending_user = _pending_2fa_user()
    show_2fa = pending_user is not None

    # SSO provider links (safe public metadata only)
    sso_providers = []
    try:
        from hms.services.qf_auth import enabled_providers
        sso_providers = [{'key': p.key, 'name': p.name, 'type': p.provider_type}
                         for p in enabled_providers() if (p.provider_type or '').lower() != 'local']
    except Exception:
        sso_providers = []

    if request.method == 'POST' and show_2fa:
        otp = (request.form.get('otp') or '').strip()
        recovery = (request.form.get('recovery_code') or '').strip()
        user = pending_user
        next_page = session.get('pending_2fa_next')
        ok = False
        used_recovery = False
        try:
            from hms.services.qf_auth import verify_totp, user_totp_record, consume_recovery_code
            if otp:
                rec = user_totp_record(user.id)
                ok = bool(rec and rec.is_enabled and rec.secret_ref and verify_totp(rec.secret_ref, otp))
            elif recovery:
                used_recovery = consume_recovery_code(user.id, recovery)
                ok = used_recovery
                if used_recovery:
                    db.session.commit()
        except Exception:
            db.session.rollback()
            ok = False
        if ok:
            session.pop('pending_2fa_user_id', None)
            session.pop('pending_2fa_next', None)
            session['auth_method'] = 'local_password+2fa' + ('+recovery' if used_recovery else '')
            _audit_auth_event('2FA_CHALLENGE_PASSED', user_id=user.id, actor_id=user.id,
                              details={'recovery': used_recovery})
            return _complete_login(user, next_page=next_page)
        _audit_auth_event('2FA_CHALLENGE_FAILED', user_id=user.id, actor_id=user.id,
                          details={'username': user.username})
        flash('Invalid two-factor code or recovery code.', 'error')
        return render_template('auth/login.html', form=form, show_2fa=True,
                               sso_providers=sso_providers, pending_username=user.username)

    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user and user.is_active and check_password_hash(user.password_hash, form.password.data):
            # 2FA gate
            needs_2fa = False
            requires_2fa = False
            has_2fa = False
            try:
                from hms.services.qf_auth import is_2fa_enabled, user_requires_2fa
                has_2fa = is_2fa_enabled(user.id)
                requires_2fa = user_requires_2fa(user)
                needs_2fa = has_2fa or requires_2fa
            except Exception:
                has_2fa = False
                requires_2fa = False
                needs_2fa = False
            if requires_2fa and not has_2fa:
                _audit_auth_event('LOGIN_BLOCKED_2FA_REQUIRED', user_id=user.id, actor_id=user.id,
                                  details={'username': user.username})
                flash('Two-factor authentication is required for your role. '
                      'Ask an administrator to help you enroll 2FA before signing in.', 'error')
                return render_template('auth/login.html', form=form, show_2fa=False, sso_providers=sso_providers)
            if needs_2fa:
                session['pending_2fa_user_id'] = user.id
                session['pending_2fa_next'] = _safe_next(request.args.get('next'))
                session['pending_2fa_started_at'] = datetime.utcnow().isoformat()
                _audit_auth_event('2FA_CHALLENGE_STARTED', user_id=user.id, actor_id=user.id,
                                  details={'username': user.username})
                flash('Enter your two-factor authentication code to continue.', 'info')
                return render_template('auth/login.html', form=form, show_2fa=True,
                                       sso_providers=sso_providers, pending_username=user.username)
            session['auth_method'] = 'local_password'
            return _complete_login(user, next_page=request.args.get('next'))
        else:
            flash('Invalid username or password', 'error')
            if user:
                log_audit_event('users', user.id, 'LOGIN_FAILED',
                              new_values={'username': form.username.data})
            _audit_auth_event('LOGIN_FAILED', user_id=(user.id if user else None),
                              details={'username': form.username.data})

    return render_template('auth/login.html', form=form, show_2fa=show_2fa,
                           sso_providers=sso_providers,
                           pending_username=(pending_user.username if pending_user else None))


@auth_bp.route('/logout')
@login_required
def logout():
    """User logout"""
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    _audit_auth_event('LOGOUT', user_id=current_user.id, actor_id=current_user.id,
                      details={'username': current_user.username})
    logout_user()
    session.clear()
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


# ---- Generic SSO protocol endpoints (framework-level, provider-key driven) ----

@auth_bp.route('/provider/<provider_key>/start')
def sso_provider_start(provider_key):
    """Start an SSO/OIDC flow for a configured provider (generic)."""
    from hms.services.qf_auth import get_provider, build_oidc_authorize_url, audit_auth
    provider = get_provider(provider_key)
    if provider is None or not provider.enabled:
        flash('Authentication provider is not available.', 'error')
        return redirect(url_for('auth.login'))
    ptype = (provider.provider_type or '').lower()
    next_page = _safe_next(request.args.get('next'))
    state = __import__('secrets').token_urlsafe(24)
    nonce = __import__('secrets').token_urlsafe(24)
    session['sso_state'] = state
    session['sso_nonce'] = nonce
    session['sso_provider'] = provider.key
    session['sso_next'] = next_page
    if ptype in ('oidc', 'oauth2'):
        redirect_uri = url_for('auth.sso_provider_callback', provider_key=provider.key, _external=True)
        try:
            url = build_oidc_authorize_url(provider, redirect_uri, state, nonce)
        except Exception as e:
            audit_auth('SSO_START_FAILED', details={'provider': provider.key, 'type': ptype, 'error': str(e)[:200]})
            flash('Could not start SSO login. Contact an administrator.', 'error')
            return redirect(url_for('auth.login'))
        audit_auth('SSO_START', details={'provider': provider.key, 'type': ptype})
        return redirect(url)
    if ptype in ('saml',):
        # Minimal SAML AuthnRequest redirect (unsigned) - IdP validates at ACS.
        acs = url_for('auth.sso_provider_acs', provider_key=provider.key, _external=True)
        idp_sso = (provider.authorization_url or '').strip()
        if not idp_sso:
            flash('SAML provider is missing SSO URL.', 'error')
            return redirect(url_for('auth.login'))
        from urllib.parse import urlencode
        req_id = '_' + __import__('secrets').token_hex(16)
        session['sso_request_id'] = req_id
        issue_instant = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')
        issuer = (provider.saml_entity_id or request.host_url.rstrip('/'))
        authn = f"""<samlp:AuthnRequest xmlns:samlp=\"urn:oasis:names:tc:SAML:2.0:protocol\" xmlns:saml=\"urn:oasis:names:tc:SAML:2.0:assertion\" ID=\"{req_id}\" Version=\"2.0\" IssueInstant=\"{issue_instant}\" Destination=\"{idp_sso}\" AssertionConsumerServiceURL=\"{acs}\" ProtocolBinding=\"urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST\"><saml:Issuer>{issuer}</saml:Issuer></samlp:AuthnRequest>"""
        import base64, zlib
        deflate = zlib.compress(authn.encode('utf-8'))[2:-4]  # raw deflate
        saml_request = base64.b64encode(deflate).decode('ascii')
        params = {'SAMLRequest': saml_request, 'RelayState': state}
        audit_auth('SSO_START', details={'provider': provider.key, 'type': ptype})
        return redirect(idp_sso + ('&' if '?' in idp_sso else '?') + urlencode(params))
    if ptype in ('ldap', 'ad', 'ldap_ad'):
        # LDAP uses the login form; redirect back with hint.
        flash('Use your directory username and password on the login form.', 'info')
        return redirect(url_for('auth.login', sso=provider.key))
    flash('Unsupported provider type.', 'error')
    return redirect(url_for('auth.login'))


@auth_bp.route('/provider/<provider_key>/callback')
def sso_provider_callback(provider_key):
    """OIDC/OAuth2 callback (generic, provider-key driven)."""
    from hms.services.qf_auth import (get_provider, exchange_oidc_code, extract_oidc_identity,
                                      resolve_sso_user, audit_auth)
    provider = get_provider(provider_key)
    if provider is None or not provider.enabled:
        flash('Authentication provider is not available.', 'error')
        return redirect(url_for('auth.login'))
    err = request.args.get('error')
    if err:
        audit_auth('SSO_CALLBACK_ERROR', details={'provider': provider_key, 'error': err})
        flash('Sign-in was cancelled or denied by the provider.', 'error')
        return redirect(url_for('auth.login'))
    state = request.args.get('state')
    if not state or state != session.get('sso_state') or provider.key != session.get('sso_provider'):
        audit_auth('SSO_CALLBACK_STATE_MISMATCH', details={'provider': provider_key})
        flash('Invalid sign-in state. Please try again.', 'error')
        return redirect(url_for('auth.login'))
    code = request.args.get('code')
    if not code:
        flash('Missing authorization code.', 'error')
        return redirect(url_for('auth.login'))
    redirect_uri = url_for('auth.sso_provider_callback', provider_key=provider.key, _external=True)
    try:
        token_response = exchange_oidc_code(provider, code, redirect_uri)
        identity = extract_oidc_identity(provider, token_response)
    except Exception as e:
        audit_auth('SSO_CALLBACK_FAILED', details={'provider': provider_key, 'error': str(e)[:200]})
        flash('SSO sign-in failed. Please try again or contact an administrator.', 'error')
        return redirect(url_for('auth.login'))

    user, ident, link_error = resolve_sso_user(provider, identity)
    if user is None:
        audit_auth('SSO_LINK_DENIED', details={'provider': provider_key, 'reason': link_error,
                                               'subject': identity.get('subject'),
                                               'email_verified': identity.get('email_verified')})
        flash('Your account is not linked to this provider. Contact an administrator.', 'error')
        return redirect(url_for('auth.login'))
    db.session.commit()
    next_page = session.pop('sso_next', None)
    for k in ('sso_state', 'sso_nonce', 'sso_provider', 'sso_request_id'):
        session.pop(k, None)
    session['auth_method'] = f'sso:{provider.provider_type}:{provider.key}'
    audit_auth('SSO_LOGIN_SUCCESS', user_id=user.id, actor_id=user.id,
               details={'provider': provider_key, 'subject': identity.get('subject')})
    return _complete_login(user, next_page=next_page)


@auth_bp.route('/provider/<provider_key>/acs', methods=['POST'])
def sso_provider_acs(provider_key):
    """SAML ACS callback (generic, provider-key driven)."""
    from hms.services.qf_auth import get_provider, parse_saml_response, resolve_sso_user, audit_auth
    provider = get_provider(provider_key)
    if provider is None or not provider.enabled or (provider.provider_type or '').lower() != 'saml':
        flash('Authentication provider is not available.', 'error')
        return redirect(url_for('auth.login'))
    saml_response = request.form.get('SAMLResponse')
    relay_state = request.form.get('RelayState')
    if relay_state and session.get('sso_state') and relay_state != session.get('sso_state'):
        audit_auth('SAML_STATE_MISMATCH', details={'provider': provider_key})
        flash('Invalid SAML sign-in state.', 'error')
        return redirect(url_for('auth.login'))
    identity, err = parse_saml_response(provider, saml_response, request_id=session.get('sso_request_id'))
    if err:
        audit_auth('SAML_CALLBACK_FAILED', details={'provider': provider_key, 'error': err})
        flash('SAML sign-in failed. Please contact an administrator.', 'error')
        return redirect(url_for('auth.login'))
    user, ident, link_error = resolve_sso_user(provider, identity)
    if user is None:
        audit_auth('SSO_LINK_DENIED', details={'provider': provider_key, 'reason': link_error,
                                               'subject': identity.get('subject')})
        flash('Your account is not linked to this provider. Contact an administrator.', 'error')
        return redirect(url_for('auth.login'))
    db.session.commit()
    next_page = session.pop('sso_next', None)
    for k in ('sso_state', 'sso_nonce', 'sso_provider', 'sso_request_id'):
        session.pop(k, None)
    session['auth_method'] = f'sso:saml:{provider.key}'
    audit_auth('SAML_LOGIN_SUCCESS', user_id=user.id, actor_id=user.id,
               details={'provider': provider_key, 'subject': identity.get('subject')})
    return _complete_login(user, next_page=next_page)
