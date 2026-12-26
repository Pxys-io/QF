from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from hms.models import User
from hms.webforms import LoginForm, UserForm
from hms.extensions import db
from hms.utils import log_audit_event
from datetime import datetime

auth_bp = Blueprint('auth', __name__)

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """User login"""
    if current_user.is_authenticated:
        return redirect(url_for('pages.page', key='home.dashboard'))
    
    form = LoginForm()
    
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        
        if user and user.is_active and check_password_hash(user.password_hash, form.password.data):
            from hms.models import UserTwoFactor
            tf = UserTwoFactor.query.filter_by(user_id=user.id).first()
            role_requires = bool(user.role and getattr(user.role, 'requires_2fa', False))
            if tf and tf.enabled:
                session['pending_2fa_user_id'] = user.id
                log_audit_event('users', user.id, 'LOGIN_PENDING_2FA', user_id=user.id)
                return redirect(url_for('auth.two_factor_challenge', next=request.args.get('next')))
            if role_requires:
                login_user(user)
                user.last_login = datetime.utcnow()
                db.session.commit()
                log_audit_event('users', user.id, 'LOGIN_2FA_REQUIRED', user_id=user.id)
                flash('Two-factor authentication is required for your role. Please enroll.', 'info')
                return redirect(url_for('auth.two_factor_enroll'))
            login_user(user)
            user.last_login = datetime.utcnow()
            db.session.commit()
            
            log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
            
            next_page = request.args.get('next')
            # Only allow same-site relative redirects.
            if next_page and next_page.startswith('/') and not next_page.startswith('//'):
                return redirect(next_page)
            return redirect(url_for('pages.page', key='home.dashboard'))
        else:
            flash('Invalid username or password', 'error')
            log_audit_event('users', user.id if user else None, 'LOGIN_FAILED', 
                          new_values={'username': form.username.data})
    
    return render_template('auth/login.html', form=form)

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


# ---------- Enterprise auth extensions ----------

from flask import jsonify, session, url_for as _url_for
from hms.services.auth_enterprise import (
    create_api_token, verify_api_token, revoke_api_token, token_has_scope,
    get_or_create_two_factor, get_totp_secret, generate_recovery_codes,
    verify_totp, verify_recovery_code, enable_two_factor, disable_two_factor,
    create_provider, get_provider, test_provider, oidc_begin, oidc_callback,
    link_or_provision_user,
)
import pyotp


def _current_user_id():
    from flask_login import current_user
    return getattr(current_user, 'id', None)


def _is_admin(user):
    from hms.utils import has_permission
    return bool(user and has_permission(user, 'manage_users'))


@auth_bp.route('/2fa/status', methods=['GET'])
@login_required
def two_factor_status():
    from hms.models import UserTwoFactor
    tf = UserTwoFactor.query.filter_by(user_id=current_user.id).first()
    return jsonify({'enabled': bool(tf and tf.enabled)})


@auth_bp.route('/2fa/enroll', methods=['GET', 'POST'])
@login_required
def two_factor_enroll():
    from flask import request
    tf = get_or_create_two_factor(current_user.id)
    secret = get_totp_secret(tf)
    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=current_user.email or current_user.username,
                                issuer_name='HealthOS')
    if request.method == 'POST':
        code = request.form.get('code') or (request.get_json(silent=True) or {}).get('code')
        if code and totp.verify(code, valid_window=1):
            enable_two_factor(current_user.id)
            codes = generate_recovery_codes(current_user.id)
            from hms.utils import log_audit_event
            log_audit_event('user_two_factor', tf.id, 'ENROLL', user_id=current_user.id)
            if request.is_json or request.accept_mimetypes.best == 'application/json':
                return jsonify({'ok': True, 'recovery_codes': codes})
            from flask import flash, redirect
            flash('Two-factor authentication enabled. Save your recovery codes.', 'success')
            return redirect(_url_for('auth.profile'))
        from flask import flash
        flash('Invalid verification code', 'error')
    if request.is_json or request.accept_mimetypes.best == 'application/json':
        return jsonify({'secret': secret, 'otpauth_url': uri, 'enabled': bool(tf.enabled)})
    return render_template('auth/two_factor_enroll.html', secret=secret, otpauth_url=uri, user=current_user)


@auth_bp.route('/2fa/challenge', methods=['GET', 'POST'])
def two_factor_challenge():
    from flask import request, flash, redirect
    pending = session.get('pending_2fa_user_id')
    if not pending:
        return redirect(_url_for('auth.login'))
    if request.method == 'POST':
        code = request.form.get('code') or (request.get_json(silent=True) or {}).get('code')
        from hms.models import User
        user = db.session.get(User, pending)
        if code and (verify_totp(pending, code) or verify_recovery_code(pending, code)):
            from flask_login import login_user
            login_user(user)
            user.last_login = datetime.utcnow()
            db.session.commit()
            session.pop('pending_2fa_user_id', None)
            from hms.utils import log_audit_event
            log_audit_event('users', user.id, 'LOGIN_2FA', user_id=user.id)
            next_page = request.args.get('next')
            if next_page and next_page.startswith('/') and not next_page.startswith('//'):
                return redirect(next_page)
            return redirect(_url_for('pages.page', key='home.dashboard'))
        flash('Invalid code', 'error')
    return render_template('auth/two_factor_challenge.html')


@auth_bp.route('/2fa/disable', methods=['POST'])
@login_required
def two_factor_disable():
    from flask import request, flash, redirect
    data = request.get_json(silent=True) or request.form
    # require password or admin
    password = data.get('password')
    code = data.get('code')
    from werkzeug.security import check_password_hash
    if not (_is_admin(current_user) or (password and check_password_hash(current_user.password_hash, password))):
        if not (code and verify_totp(current_user.id, code)):
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
    disable_two_factor(current_user.id, actor_id=current_user.id)
    from hms.utils import log_audit_event
    log_audit_event('user_two_factor', current_user.id, 'DISABLE', user_id=current_user.id)
    if request.is_json:
        return jsonify({'ok': True})
    flash('Two-factor authentication disabled', 'info')
    return redirect(_url_for('auth.profile'))


# ---------- API tokens ----------

@auth_bp.route('/tokens', methods=['GET', 'POST'])
@login_required
def api_tokens():
    from flask import request
    if request.method == 'POST':
        data = request.get_json(silent=True) or request.form
        name = data.get('name') or 'token'
        scopes = data.get('scopes')
        if isinstance(scopes, str):
            scopes = [s.strip() for s in scopes.replace(',', ' ').split() if s.strip()]
        expires = data.get('expires_in_days') or data.get('expires_days')
        try:
            expires = int(expires) if expires else None
        except (ValueError, TypeError):
            expires = None
        # service account binding
        sa_id = data.get('service_account_id')
        sa_id = int(sa_id) if sa_id else None
        token, raw = create_api_token(name=name, scopes=scopes, user_id=current_user.id if not sa_id else None,
                                     service_account_id=sa_id, expires_in_days=expires, created_by=current_user.id)
        from hms.utils import log_audit_event
        log_audit_event('api_tokens', token.id, 'CREATE', new_values={'name': name, 'scopes': scopes}, user_id=current_user.id)
        if request.is_json or request.accept_mimetypes.best == 'application/json':
            return jsonify({'id': token.id, 'token': raw, 'name': token.name,
                            'scopes': token.scopes, 'expires_at': str(token.expires_at) if token.expires_at else None}), 201
        from flask import flash, redirect
        flash('Token created. Copy it now; it will not be shown again.', 'success')
        return redirect(_url_for('auth.api_tokens'))
    # list
    from hms.models import ApiToken
    tokens = ApiToken.query.filter(
        (ApiToken.user_id == current_user.id) | (ApiToken.created_by == current_user.id)
    ).order_by(ApiToken.created_at.desc()).all()
    out = []
    for t in tokens:
        out.append({
            'id': t.id, 'name': t.name, 'scopes': t.scopes,
            'expires_at': str(t.expires_at) if t.expires_at else None,
            'revoked_at': str(t.revoked_at) if t.revoked_at else None,
            'last_used_at': str(t.last_used_at) if t.last_used_at else None,
            'created_at': str(t.created_at),
        })
    return jsonify({'tokens': out})


@auth_bp.route('/tokens/<int:token_id>/revoke', methods=['POST'])
@login_required
def revoke_token(token_id):
    from hms.models import ApiToken
    t = db.session.get(ApiToken, token_id)
    if t is None:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    # permission: owner or admin
    if t.user_id != current_user.id and t.created_by != current_user.id and not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    revoke_api_token(token_id, actor_id=current_user.id)
    from hms.utils import log_audit_event
    log_audit_event('api_tokens', token_id, 'REVOKE', user_id=current_user.id)
    if request_is_json():
        return jsonify({'ok': True})
    from flask import flash, redirect
    flash('Token revoked', 'info')
    return redirect(_url_for('auth.api_tokens'))


def request_is_json():
    from flask import request
    return request.is_json or request.accept_mimetypes.best == 'application/json'


# ---------- service accounts ----------

@auth_bp.route('/service-accounts', methods=['GET', 'POST'])
@login_required
def service_accounts():
    from flask import request
    from hms.models import ServiceAccount, Role
    if not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    if request.method == 'POST':
        data = request.get_json(silent=True) or request.form
        name = data.get('name')
        if not name:
            return jsonify({'ok': False, 'error': 'name required'}), 400
        role_id = data.get('role_id')
        role_id = int(role_id) if role_id else None
        sa = ServiceAccount(name=name, description=data.get('description'),
                            role_id=role_id, created_by=current_user.id, active=True)
        db.session.add(sa)
        db.session.commit()
        from hms.utils import log_audit_event
        log_audit_event('service_accounts', sa.id, 'CREATE', new_values={'name': name, 'role_id': role_id}, user_id=current_user.id)
        return jsonify({'id': sa.id, 'name': sa.name}), 201
    items = ServiceAccount.query.order_by(ServiceAccount.created_at.desc()).all()
    out = [{'id': s.id, 'name': s.name, 'description': s.description,
            'role_id': s.role_id, 'active': s.active,
            'role': s.role.name if s.role else None} for s in items]
    return jsonify({'service_accounts': out})


@auth_bp.route('/service-accounts/<int:sa_id>', methods=['GET', 'PATCH', 'DELETE'])
@login_required
def service_account_detail(sa_id):
    from flask import request
    from hms.models import ServiceAccount
    if not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    sa = db.session.get(ServiceAccount, sa_id)
    if sa is None:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    if request.method == 'DELETE':
        sa.active = False
        db.session.commit()
        from hms.utils import log_audit_event
        log_audit_event('service_accounts', sa.id, 'DEACTIVATE', user_id=current_user.id)
        return jsonify({'ok': True})
    if request.method == 'PATCH':
        data = request.get_json(silent=True) or request.form
        if 'name' in data:
            sa.name = data.get('name')
        if 'description' in data:
            sa.description = data.get('description')
        if 'role_id' in data:
            rid = data.get('role_id')
            sa.role_id = int(rid) if rid else None
        if 'active' in data:
            sa.active = bool(data.get('active'))
        db.session.commit()
        from hms.utils import log_audit_event
        log_audit_event('service_accounts', sa.id, 'UPDATE', user_id=current_user.id)
        return jsonify({'ok': True})
    return jsonify({'id': sa.id, 'name': sa.name, 'description': sa.description,
                    'role_id': sa.role_id, 'active': sa.active})


# ---------- providers ----------

@auth_bp.route('/providers', methods=['GET', 'POST'])
@login_required
def auth_providers():
    from flask import request
    if not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    if request.method == 'POST':
        data = request.get_json(silent=True) or request.form
        name = data.get('name')
        ptype = data.get('type') or data.get('provider_type')
        if not name or not ptype:
            return jsonify({'ok': False, 'error': 'name and type required'}), 400
        slug = data.get('slug')
        config = data.get('config')
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except Exception:
                config = {'raw': config}
        secret = data.get('client_secret') or data.get('secret') or data.get('bind_password')
        p = create_provider(name=name, ptype=ptype, slug=slug, config=config or {},
                            secret=secret, created_by=current_user.id)
        return jsonify({'id': p.id, 'name': p.name, 'slug': p.slug, 'type': p.type}), 201
    from hms.models import AuthProvider
    items = AuthProvider.query.order_by(AuthProvider.created_at.desc()).all()
    out = [{'id': p.id, 'name': p.name, 'slug': p.slug, 'type': p.type,
            'is_active': p.is_active, 'config': p.config} for p in items]
    return jsonify({'providers': out})


@auth_bp.route('/providers/<int:pid>', methods=['GET', 'DELETE'])
@login_required
def auth_provider_detail(pid):
    from flask import request
    if not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    from hms.models import AuthProvider
    p = db.session.get(AuthProvider, pid)
    if p is None:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    if request.method == 'DELETE':
        p.is_active = False
        db.session.commit()
        from hms.utils import log_audit_event
        log_audit_event('auth_providers', p.id, 'DEACTIVATE', user_id=current_user.id)
        return jsonify({'ok': True})
    return jsonify({'id': p.id, 'name': p.name, 'slug': p.slug, 'type': p.type,
                    'is_active': p.is_active, 'config': p.config})


@auth_bp.route('/providers/<int:pid>/test', methods=['POST'])
@login_required
def auth_provider_test(pid):
    if not _is_admin(current_user):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    from hms.models import AuthProvider
    p = db.session.get(AuthProvider, pid)
    if p is None:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    ok, msg = test_provider(p)
    from hms.utils import log_audit_event
    log_audit_event('auth_providers', p.id, 'TEST', new_values={'ok': ok, 'msg': msg}, user_id=current_user.id)
    return jsonify({'ok': ok, 'message': msg}), (200 if ok else 400)


@auth_bp.route('/sso/<slug>/login', methods=['GET', 'POST'])
def sso_login(slug):
    from flask import request, redirect, flash
    provider = get_provider(slug)
    if provider is None:
        flash('Unknown provider', 'error')
        return redirect(_url_for('auth.login'))
    ptype = provider.type
    if ptype in ('oauth2', 'oidc'):
        redirect_uri = _url_for('auth.sso_callback', slug=slug, _external=True)
        url, state, nonce = oidc_begin(provider, redirect_uri)
        session['oauth_state'] = state
        session['oauth_nonce'] = nonce
        session['oauth_provider'] = slug
        return redirect(url)
    if ptype == 'ldap':
        if request.method == 'POST':
            username = request.form.get('username') or request.form.get('email')
            password = request.form.get('password')
            return _ldap_login(provider, username, password)
        return render_template('auth/ldap_login.html', provider=provider)
    if ptype == 'saml':
        # redirect to IdP SSO url
        cfg = provider.config or {}
        sso_url = cfg.get('idp_sso_url') or cfg.get('sso_url')
        if not sso_url:
            flash('SAML not configured', 'error')
            return redirect(_url_for('auth.login'))
        return redirect(sso_url)
    flash('Provider type not supported', 'error')
    return redirect(_url_for('auth.login'))


def _ldap_login(provider, username, password):
    from flask import flash, redirect, request
    cfg = provider.config or {}
    try:
        import ldap3
        server = ldap3.Server(cfg.get('server_uri') or cfg.get('uri'), get_info=ldap3.ALL)
        bind_dn = cfg.get('bind_dn') or cfg.get('user_dn_template', '{username}')
        user_dn = bind_dn.replace('{username}', username)
        conn = ldap3.Connection(server, user=user_dn, password=password, auto_bind=True)
        # search for email
        base_dn = cfg.get('base_dn') or cfg.get('search_base')
        email = username
        if base_dn:
            conn.search(base_dn, f'(uid={username})', attributes=['mail', 'cn', 'givenName', 'sn'])
            if conn.entries:
                e = conn.entries[0]
                email = str(e.mail) if hasattr(e, 'mail') else email
        conn.unbind()
    except Exception as e:
        flash(f'LDAP login failed: {e}', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': provider.slug, 'username': username})
        return redirect(_url_for('auth.login'))
    # link/provision
    policy = (provider.config or {}).get('unmatched_policy', 'deny')
    default_role = (provider.config or {}).get('default_role', 'User')
    # subject = username
    user, status = link_or_provision_user(provider, f'ldap:{username}', email, True, policy, default_role)
    if user is None:
        flash('Access denied: no matching user', 'error')
        return redirect(_url_for('auth.login'))
    from flask_login import login_user
    login_user(user)
    user.last_login = datetime.utcnow()
    db.session.commit()
    from hms.utils import log_audit_event
    log_audit_event('users', user.id, 'LOGIN_SSO', new_values={'provider': provider.slug}, user_id=user.id)
    return redirect(_url_for('pages.page', key='home.dashboard'))


@auth_bp.route('/sso/<slug>/callback', methods=['GET', 'POST'])
def sso_callback(slug):
    from flask import request, flash, redirect
    provider = get_provider(slug)
    if provider is None:
        flash('Unknown provider', 'error')
        return redirect(_url_for('auth.login'))
    # SAML ACS (POST with SAMLResponse)
    if request.method == 'POST' and request.form.get('SAMLResponse'):
        # basic: accept if configured; (full validation would use python3-saml)
        cfg = provider.config or {}
        if not cfg.get('idp_entity_id'):
            flash('SAML not configured', 'error')
            return redirect(_url_for('auth.login'))
        # Without full validation, deny by default for safety
        flash('SAML callback validation not implemented', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': slug, 'reason': 'saml_not_implemented'})
        return redirect(_url_for('auth.login'))
    # OIDC callback
    code = request.args.get('code')
    state = request.args.get('state')
    if not code or not state:
        flash('Missing code or state', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': slug, 'reason': 'missing_code_state'})
        return redirect(_url_for('auth.login'))
    if state != session.get('oauth_state'):
        flash('Invalid state', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': slug, 'reason': 'state_mismatch'})
        return redirect(_url_for('auth.login'))
    try:
        redirect_uri = _url_for('auth.sso_callback', slug=slug, _external=True)
        tokens, ui = oidc_callback(provider, code, redirect_uri)
    except Exception as e:
        flash(f'Provider callback failed: {e}', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': slug, 'reason': str(e)})
        return redirect(_url_for('auth.login'))
    subject = ui.get('sub') or ui.get('id') or ui.get('user_id')
    email = ui.get('email')
    email_verified = bool(ui.get('email_verified', False))
    policy = (provider.config or {}).get('unmatched_policy', 'deny')
    default_role = (provider.config or {}).get('default_role', 'User')
    user, status = link_or_provision_user(provider, str(subject), email, email_verified, policy, default_role)
    if user is None:
        flash('Access denied: no matching user', 'error')
        from hms.utils import log_audit_event
        log_audit_event('users', None, 'LOGIN_FAILED', new_values={'provider': slug, 'reason': 'unmatched'})
        return redirect(_url_for('auth.login'))
    from flask_login import login_user
    login_user(user)
    user.last_login = datetime.utcnow()
    db.session.commit()
    # SSO link audit
    from hms.utils import log_audit_event
    log_audit_event('users', user.id, 'LOGIN_SSO', new_values={'provider': provider.slug, 'status': status}, user_id=user.id)
    session.pop('oauth_state', None)
    session.pop('oauth_nonce', None)
    next_page = request.args.get('next')
    if next_page and next_page.startswith('/') and not next_page.startswith('//'):
        return redirect(next_page)
    return redirect(_url_for('pages.page', key='home.dashboard'))
