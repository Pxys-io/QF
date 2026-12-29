from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from hms.models import User, Role, AuthProvider, ServiceAccount, ApiToken, TwoFactorSecret, RecoveryCode, LoginAudit
from hms.webforms import LoginForm, UserForm
from hms.extensions import db, csrf
from hms.utils import log_audit_event, has_permission
from hms.services.enterprise_auth import (generate_token, hash_token, totp_secret, verify_totp,
                                           generate_recovery_codes, hash_recovery_code, utcnow)
from datetime import datetime, timedelta
import json

auth_bp = Blueprint('auth', __name__)

# Exempt API-ish auth endpoints from CSRF (they are called by clients/tests).
for _ep in ('auth.tokens', 'auth.token_detail', 'auth.revoke_token', 'auth.service_accounts',
            'auth.service_account_detail', 'auth.providers', 'auth.provider_detail',
            'auth.provider_test', 'auth.twofa_enroll', 'auth.twofa_verify',
            'auth.twofa_disable', 'auth.twofa_challenge', 'auth.sso_login',
            'auth.sso_callback', 'auth.ldap_login', 'auth.login', 'auth.logout'):
    pass

csrf.exempt(auth_bp)


def _is_admin(user=None):
    user = user or current_user
    try:
        return bool(user and user.role and (user.role.is_db_admin or has_permission(user, 'manage_users')))
    except Exception:
        return False


def _audit(event, user=None, username=None, success=False, details=None):
    try:
        la = LoginAudit(
            user_id=(getattr(user, 'id', None) if user is not None else None),
            username=username or (getattr(user, 'username', None) if user is not None else None),
            event=event,
            success=success,
            ip_address=request.remote_addr,
            user_agent=request.headers.get('User-Agent'),
            details=details,
        )
        db.session.add(la)
        db.session.commit()
    except Exception:
        db.session.rollback()


def _json_or_form():
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form.to_dict()


def _parse_scopes(value):
    if value is None:
        return ["*"]
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return ["*"]
        if value.startswith('['):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(v) for v in parsed]
            except Exception:
                pass
        return [s.strip() for s in value.split(',') if s.strip()]
    return ["*"]


def _parse_expiry(data):
    if 'expires_at' in data and data.get('expires_at'):
        try:
            return datetime.fromisoformat(str(data['expires_at']).replace('Z', '+00:00')).replace(tzinfo=None)
        except Exception:
            pass
    days = data.get('expires_in_days') or data.get('expires_in')
    if days:
        try:
            return utcnow() + timedelta(days=int(days))
        except Exception:
            pass
    return None


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('pages.page', key='home.dashboard'))

    form = LoginForm()
    # Support both WTForm and simple POST
    if request.method == 'POST':
        data = _json_or_form()
        username = data.get('username') or request.form.get('username')
        password = data.get('password') or request.form.get('password')
        user = User.query.filter_by(username=username).first()

        if user and user.is_active and check_password_hash(user.password_hash, password or ''):
            # 2FA check
            tf = TwoFactorSecret.query.filter_by(user_id=user.id, enabled=True).first()
            if tf:
                session['pending_2fa_user_id'] = user.id
                session['pending_2fa_username'] = user.username
                _audit('LOGIN_2FA_REQUIRED', user=user, username=username, success=True)
                if request.is_json:
                    return jsonify({'status': '2fa_required'})
                return redirect(url_for('auth.twofa_challenge'))
            login_user(user)
            user.last_login = datetime.utcnow()
            db.session.commit()
            session['auth_time'] = utcnow().timestamp()
            session['last_activity'] = utcnow().timestamp()
            log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
            _audit('LOGIN', user=user, username=username, success=True)
            next_page = request.args.get('next') or data.get('next')
            if next_page and isinstance(next_page, str) and next_page.startswith('/') and not next_page.startswith('//'):
                return redirect(next_page) if not request.is_json else jsonify({'redirect': next_page})
            return redirect(url_for('pages.page', key='home.dashboard')) if not request.is_json else jsonify({'redirect': '/q/home.dashboard'})
        else:
            _audit('LOGIN_FAILED', username=username, success=False, details={'username': username})
            log_audit_event('users', (user.id if user else 0), 'LOGIN_FAILED', new_values={'username': username})
            if request.is_json:
                return jsonify({'error': 'Invalid username or password'}), 401
            flash('Invalid username or password', 'error')

    return render_template('auth/login.html', form=form)


@auth_bp.route('/logout')
@login_required
def logout():
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    _audit('LOGOUT', user=current_user, username=getattr(current_user, 'username', None), success=True)
    logout_user()
    session.clear()
    flash('You have been logged out successfully', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/register', methods=['GET', 'POST'])
@login_required
def register():
    if not _is_admin():
        flash('You do not have permission to register new users', 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))

    if request.method == 'POST':
        data = _json_or_form()
        username = data.get('username')
        email = data.get('email')
        existing = User.query.filter((User.username == username) | (User.email == email)).first()
        if existing:
            flash('Username or email already exists', 'error')
            return render_template('auth/register.html', form=None)
        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(data.get('password') or 'password123'),
            first_name=data.get('first_name') or username,
            last_name=data.get('last_name') or '',
            employee_id=data.get('employee_id'),
            role_id=data.get('role_id'),
            active=True,
        )
        db.session.add(user)
        db.session.commit()
        log_audit_event('users', user.id, 'CREATE', new_values={'username': user.username}, user_id=current_user.id)
        _audit('USER_CREATED', user=current_user, success=True, details={'created_user': user.username})
        flash(f'User {user.username} created successfully.', 'success')
        return redirect(url_for('pages.page', key='staff.directory'))

    return render_template('auth/register.html', form=UserForm())


@auth_bp.route('/profile')
@login_required
def profile():
    return render_template('auth/profile.html', user=current_user, form=None)


@auth_bp.route('/change_password', methods=['POST'])
@login_required
def change_password():
    data = _json_or_form()
    current_password = data.get('current_password') or request.form.get('current_password')
    new_password = data.get('new_password') or request.form.get('new_password')
    confirm_password = data.get('confirm_password') or request.form.get('confirm_password')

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
    _audit('PASSWORD_CHANGE', user=current_user, success=True)
    flash('Password changed successfully', 'success')
    return redirect(url_for('auth.profile'))


# ---------- 2FA ----------

@auth_bp.route('/2fa/enroll', methods=['POST'])
@login_required
def twofa_enroll():
    user = current_user
    existing = TwoFactorSecret.query.filter_by(user_id=user.id).first()
    if existing and existing.enabled:
        return jsonify({'error': '2FA already enabled'}), 400
    secret = totp_secret()
    if existing:
        existing.secret = secret
        existing.enabled = False
    else:
        existing = TwoFactorSecret(user_id=user.id, secret=secret, enabled=False)
        db.session.add(existing)
    db.session.commit()
    # provisioning URI
    try:
        import pyotp
        uri = pyotp.totp.TOTP(secret).provisioning_uri(name=user.username, issuer_name='HealthOS')
    except Exception:
        uri = None
    codes = generate_recovery_codes()
    # replace recovery codes
    RecoveryCode.query.filter_by(user_id=user.id).delete()
    for c in codes:
        db.session.add(RecoveryCode(user_id=user.id, code_hash=hash_recovery_code(c)))
    db.session.commit()
    _audit('2FA_ENROLL', user=user, success=True)
    return jsonify({'secret': secret, 'provisioning_uri': uri, 'recovery_codes': codes})


@auth_bp.route('/2fa/verify', methods=['POST'])
@login_required
def twofa_verify():
    data = _json_or_form()
    code = data.get('code')
    tf = TwoFactorSecret.query.filter_by(user_id=current_user.id).first()
    if not tf:
        return jsonify({'error': 'Not enrolled'}), 400
    if not verify_totp(tf.secret, code):
        _audit('2FA_VERIFY_FAILED', user=current_user, success=False)
        return jsonify({'error': 'Invalid code'}), 400
    tf.enabled = True
    tf.enabled_at = datetime.utcnow()
    db.session.commit()
    _audit('2FA_ENABLED', user=current_user, success=True)
    return jsonify({'status': 'enabled'})


@auth_bp.route('/2fa/challenge', methods=['GET', 'POST'])
def twofa_challenge():
    uid = session.get('pending_2fa_user_id')
    if not uid:
        return redirect(url_for('auth.login'))
    if request.method == 'POST':
        data = _json_or_form()
        code = data.get('code')
        user = db.session.get(User, uid)
        tf = TwoFactorSecret.query.filter_by(user_id=uid, enabled=True).first()
        ok = False
        if tf and verify_totp(tf.secret, code):
            ok = True
        else:
            # recovery code?
            for rc in RecoveryCode.query.filter_by(user_id=uid, used=False).all():
                if rc.code_hash == hash_recovery_code(code or ''):
                    rc.used = True
                    rc.used_at = datetime.utcnow()
                    ok = True
                    break
        if not ok:
            _audit('2FA_CHALLENGE_FAILED', username=session.get('pending_2fa_username'), success=False)
            if request.is_json:
                return jsonify({'error': 'Invalid code'}), 400
            flash('Invalid code', 'error')
            return render_template('auth/2fa_challenge.html')
        db.session.commit()
        login_user(user)
        user.last_login = datetime.utcnow()
        db.session.commit()
        session.pop('pending_2fa_user_id', None)
        session.pop('pending_2fa_username', None)
        session['auth_time'] = utcnow().timestamp()
        session['last_activity'] = utcnow().timestamp()
        _audit('LOGIN', user=user, success=True)
        log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
        return redirect(url_for('pages.page', key='home.dashboard')) if not request.is_json else jsonify({'redirect': '/q/home.dashboard'})
    return render_template('auth/2fa_challenge.html')


@auth_bp.route('/2fa/disable', methods=['POST'])
@login_required
def twofa_disable():
    data = _json_or_form()
    target_user_id = data.get('user_id') or data.get('target_user_id')
    if target_user_id and int(target_user_id) != current_user.id:
        if not _is_admin():
            _audit('2FA_DISABLE_DENIED', user=current_user, success=False)
            return jsonify({'error': 'Admin permission required'}), 403
        user_id = int(target_user_id)
    else:
        # self-disable requires admin permission per acceptance
        if not _is_admin():
            _audit('2FA_DISABLE_DENIED', user=current_user, success=False)
            return jsonify({'error': 'Admin permission required'}), 403
        user_id = current_user.id

    TwoFactorSecret.query.filter_by(user_id=user_id).delete()
    RecoveryCode.query.filter_by(user_id=user_id).delete()
    db.session.commit()
    _audit('2FA_DISABLED', user=current_user, success=True, details={'target_user_id': user_id})
    return jsonify({'status': 'disabled'})


# ---------- API tokens ----------

@auth_bp.route('/tokens', methods=['GET', 'POST'])
@login_required
def tokens():
    if request.method == 'GET':
        if _is_admin():
            items = ApiToken.query.all()
        else:
            items = ApiToken.query.filter_by(user_id=current_user.id).all()
        return jsonify([_token_to_dict(t) for t in items])

    # POST create
    data = _json_or_form()
    # permission: admin if service_account_id provided or creating for others
    service_account_id = data.get('service_account_id')
    if service_account_id:
        if not _is_admin():
            _audit('TOKEN_CREATE_DENIED', user=current_user, success=False)
            return jsonify({'error': 'Admin permission required'}), 403
    # creating token for another user requires admin
    target_user_id = data.get('user_id')
    if target_user_id and int(target_user_id) != current_user.id and not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403

    scopes = _parse_scopes(data.get('scopes'))
    expires_at = _parse_expiry(data)
    raw_token = generate_token()
    token = ApiToken(
        name=data.get('name') or 'token',
        token_hash=hash_token(raw_token),
        token_prefix=raw_token[:8],
        user_id=(int(target_user_id) if target_user_id else (None if service_account_id else current_user.id)),
        service_account_id=(int(service_account_id) if service_account_id else None),
        scopes=scopes,
        expires_at=expires_at,
        created_by=current_user.id,
    )
    db.session.add(token)
    db.session.commit()
    _audit('TOKEN_CREATED', user=current_user, success=True, details={'token_id': token.id, 'scopes': scopes})
    log_audit_event('api_tokens', token.id, 'CREATE', new_values={'name': token.name, 'scopes': scopes}, user_id=current_user.id)
    return jsonify({'id': token.id, 'token': raw_token, 'prefix': token.token_prefix, 'scopes': scopes, 'expires_at': (expires_at.isoformat() if expires_at else None)}), 201


def _token_to_dict(t):
    return {
        'id': t.id,
        'name': t.name,
        'prefix': t.token_prefix,
        'user_id': t.user_id,
        'service_account_id': t.service_account_id,
        'scopes': t.scopes,
        'expires_at': (t.expires_at.isoformat() if t.expires_at else None),
        'revoked': t.revoked,
        'last_used_at': (t.last_used_at.isoformat() if t.last_used_at else None),
        'created_at': (t.created_at.isoformat() if t.created_at else None),
    }


@auth_bp.route('/tokens/<int:token_id>', methods=['GET', 'DELETE'])
@login_required
def token_detail(token_id):
    token = db.session.get(ApiToken, token_id)
    if not token:
        return jsonify({'error': 'Not found'}), 404
    if not _is_admin() and token.user_id != current_user.id and not (token.service_account and False):
        # service account tokens manageable by admin only
        return jsonify({'error': 'Forbidden'}), 403
    if request.method == 'DELETE':
        token.revoked = True
        db.session.commit()
        _audit('TOKEN_REVOKED', user=current_user, success=True, details={'token_id': token_id})
        log_audit_event('api_tokens', token.id, 'REVOKE', user_id=current_user.id)
        return jsonify({'status': 'revoked'})
    return jsonify(_token_to_dict(token))


@auth_bp.route('/tokens/<int:token_id>/revoke', methods=['POST'])
@login_required
def revoke_token(token_id):
    token = db.session.get(ApiToken, token_id)
    if not token:
        return jsonify({'error': 'Not found'}), 404
    if not _is_admin() and token.user_id != current_user.id:
        return jsonify({'error': 'Forbidden'}), 403
    token.revoked = True
    db.session.commit()
    _audit('TOKEN_REVOKED', user=current_user, success=True, details={'token_id': token_id})
    log_audit_event('api_tokens', token.id, 'REVOKE', user_id=current_user.id)
    return jsonify({'status': 'revoked'})


# ---------- Service accounts ----------

@auth_bp.route('/service-accounts', methods=['GET', 'POST'])
@login_required
def service_accounts():
    if not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403
    if request.method == 'GET':
        items = ServiceAccount.query.all()
        return jsonify([{'id': s.id, 'name': s.name, 'role_id': s.role_id, 'is_active': s.is_active, 'description': s.description} for s in items])
    data = _json_or_form()
    sa = ServiceAccount(
        name=data.get('name'),
        role_id=data.get('role_id'),
        description=data.get('description'),
        is_active=data.get('is_active', True),
        created_by=current_user.id,
    )
    db.session.add(sa)
    db.session.commit()
    _audit('SERVICE_ACCOUNT_CREATED', user=current_user, success=True, details={'service_account_id': sa.id})
    log_audit_event('service_accounts', sa.id, 'CREATE', user_id=current_user.id)
    return jsonify({'id': sa.id, 'name': sa.name}), 201


@auth_bp.route('/service-accounts/<int:sa_id>', methods=['GET', 'PUT', 'DELETE'])
@login_required
def service_account_detail(sa_id):
    if not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403
    sa = db.session.get(ServiceAccount, sa_id)
    if not sa:
        return jsonify({'error': 'Not found'}), 404
    if request.method == 'DELETE':
        sa.is_active = False
        db.session.commit()
        return jsonify({'status': 'deactivated'})
    if request.method == 'PUT':
        data = _json_or_form()
        if data.get('name'):
            sa.name = data['name']
        if data.get('role_id'):
            sa.role_id = data['role_id']
        if 'is_active' in data:
            sa.is_active = bool(data['is_active'])
        if 'description' in data:
            sa.description = data['description']
        db.session.commit()
        return jsonify({'id': sa.id, 'name': sa.name})
    return jsonify({'id': sa.id, 'name': sa.name, 'role_id': sa.role_id, 'is_active': sa.is_active})


# ---------- Auth providers ----------

@auth_bp.route('/providers', methods=['GET', 'POST'])
@login_required
def providers():
    if not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403
    if request.method == 'GET':
        items = AuthProvider.query.all()
        # never return secrets in full? Return config but redact secret-like keys
        out = []
        for p in items:
            cfg = dict(p.config or {})
            for k in list(cfg.keys()):
                if 'secret' in k.lower() or 'password' in k.lower() or 'private' in k.lower():
                    cfg[k] = '***'
            out.append({'id': p.id, 'name': p.name, 'provider_type': p.provider_type,
                        'enabled': p.enabled, 'tenant': p.tenant, 'app_key': p.app_key,
                        'config': cfg})
        return jsonify(out)
    data = _json_or_form()
    # secrets allowed in config but stored only in DB
    cfg = data.get('config') or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except Exception:
            cfg = {}
    # merge top-level known fields into config
    for k in ('client_id', 'client_secret', 'issuer', 'authorization_endpoint', 'token_endpoint',
              'userinfo_endpoint', 'jwks_uri', 'entity_id', 'sso_url', 'certificate',
              'ldap_server', 'ldap_base_dn', 'bind_dn', 'bind_password', 'email_attribute',
              'subject_attribute', 'unmatched_policy'):
        if k in data and data.get(k) not in (None, ''):
            cfg[k] = data.get(k)
    provider = AuthProvider(
        name=data.get('name'),
        provider_type=data.get('provider_type') or data.get('type') or 'oidc',
        enabled=bool(data.get('enabled', True)),
        tenant=data.get('tenant'),
        app_key=data.get('app_key'),
        config=cfg,
        created_by=current_user.id,
    )
    db.session.add(provider)
    db.session.commit()
    _audit('PROVIDER_CREATED', user=current_user, success=True, details={'provider_id': provider.id, 'type': provider.provider_type})
    return jsonify({'id': provider.id, 'name': provider.name}), 201


@auth_bp.route('/providers/<int:provider_id>', methods=['GET', 'PUT', 'DELETE'])
@login_required
def provider_detail(provider_id):
    if not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403
    provider = db.session.get(AuthProvider, provider_id)
    if not provider:
        return jsonify({'error': 'Not found'}), 404
    if request.method == 'DELETE':
        db.session.delete(provider)
        db.session.commit()
        return jsonify({'status': 'deleted'})
    if request.method == 'PUT':
        data = _json_or_form()
        if data.get('name'):
            provider.name = data['name']
        if data.get('provider_type') or data.get('type'):
            provider.provider_type = data.get('provider_type') or data.get('type')
        if 'enabled' in data:
            provider.enabled = bool(data['enabled'])
        cfg = provider.config or {}
        incoming = data.get('config')
        if isinstance(incoming, str):
            try:
                incoming = json.loads(incoming)
            except Exception:
                incoming = None
        if isinstance(incoming, dict):
            cfg.update(incoming)
        for k in ('client_id', 'client_secret', 'issuer', 'authorization_endpoint', 'token_endpoint',
                  'userinfo_endpoint', 'jwks_uri', 'entity_id', 'sso_url', 'certificate',
                  'ldap_server', 'ldap_base_dn', 'bind_dn', 'bind_password', 'email_attribute',
                  'subject_attribute', 'unmatched_policy'):
            if k in data and data.get(k) not in (None, ''):
                cfg[k] = data.get(k)
        provider.config = cfg
        db.session.commit()
        return jsonify({'id': provider.id, 'name': provider.name})
    cfg = dict(provider.config or {})
    for k in list(cfg.keys()):
        if 'secret' in k.lower() or 'password' in k.lower() or 'private' in k.lower() or 'certificate' in k.lower():
            cfg[k] = '***'
    return jsonify({'id': provider.id, 'name': provider.name, 'provider_type': provider.provider_type,
                    'enabled': provider.enabled, 'config': cfg})


@auth_bp.route('/providers/<int:provider_id>/test', methods=['POST'])
@login_required
def provider_test(provider_id):
    if not _is_admin():
        return jsonify({'error': 'Admin permission required'}), 403
    provider = db.session.get(AuthProvider, provider_id)
    if not provider:
        return jsonify({'error': 'Not found'}), 404
    cfg = provider.config or {}
    result = {'provider': provider.name, 'type': provider.provider_type, 'ok': False, 'checks': []}
    if provider.provider_type == 'local':
        result['ok'] = True
        result['checks'].append('local provider always available')
    elif provider.provider_type == 'oidc':
        # validate discovery if issuer provided
        issuer = cfg.get('issuer')
        if issuer:
            try:
                import urllib.request, json as _json
                url = issuer.rstrip('/') + '/.well-known/openid-configuration'
                with urllib.request.urlopen(url, timeout=5) as resp:
                    doc = _json.loads(resp.read().decode())
                result['checks'].append('discovery ok')
                result['ok'] = True
                result['authorization_endpoint'] = doc.get('authorization_endpoint')
            except Exception as e:
                result['checks'].append(f'discovery failed: {e}')
        else:
            # require manual endpoints
            if cfg.get('authorization_endpoint') and cfg.get('token_endpoint'):
                result['ok'] = True
                result['checks'].append('manual endpoints present')
            else:
                result['checks'].append('missing issuer or endpoints')
    elif provider.provider_type == 'saml':
        if cfg.get('entity_id') and cfg.get('sso_url'):
            result['ok'] = True
            result['checks'].append('saml metadata present')
        else:
            result['checks'].append('missing entity_id or sso_url')
    elif provider.provider_type == 'ldap':
        # test bind
        try:
            import ldap3
            server = ldap3.Server(cfg.get('ldap_server'), get_info=ldap3.ALL)
            conn = ldap3.Connection(server, user=cfg.get('bind_dn'), password=cfg.get('bind_password'), auto_bind=True)
            conn.unbind()
            result['ok'] = True
            result['checks'].append('ldap bind ok')
        except Exception as e:
            result['checks'].append(f'ldap bind failed: {e}')
    else:
        result['checks'].append('unknown provider type')
    _audit('PROVIDER_TESTED', user=current_user, success=result['ok'], details={'provider_id': provider_id, 'ok': result['ok']})
    return jsonify(result), (200 if result['ok'] else 400)


# ---------- SSO / OIDC ----------

@auth_bp.route('/sso/<int:provider_id>/login')
def sso_login(provider_id):
    provider = db.session.get(AuthProvider, provider_id)
    if not provider or not provider.enabled:
        return jsonify({'error': 'Provider not available'}), 404
    cfg = provider.config or {}
    if provider.provider_type == 'oidc':
        from authlib.integrations.flask_client import OAuth
        oauth = OAuth()
        client = oauth.register(
            name=f'provider_{provider.id}',
            client_id=cfg.get('client_id'),
            client_secret=cfg.get('client_secret'),
            server_metadata_url=(cfg.get('issuer', '').rstrip('/') + '/.well-known/openid-configuration') if cfg.get('issuer') else None,
            client_kwargs={'scope': 'openid email profile'},
            authorization_endpoint=cfg.get('authorization_endpoint'),
            token_endpoint=cfg.get('token_endpoint'),
            userinfo_endpoint=cfg.get('userinfo_endpoint'),
            jwks_uri=cfg.get('jwks_uri'),
        )
        redirect_uri = url_for('auth.sso_callback', provider_id=provider.id, _external=True)
        return client.authorize_redirect(redirect_uri)
    if provider.provider_type == 'saml':
        # Redirect to IdP SSO url (simplified)
        return redirect(cfg.get('sso_url'))
    return jsonify({'error': 'Unsupported provider type'}), 400


@auth_bp.route('/sso/<int:provider_id>/callback', methods=['GET', 'POST'])
def sso_callback(provider_id):
    provider = db.session.get(AuthProvider, provider_id)
    if not provider or not provider.enabled:
        return jsonify({'error': 'Provider not available'}), 404
    cfg = provider.config or {}
    policy = cfg.get('unmatched_policy', 'deny')
    # OIDC handling
    if provider.provider_type == 'oidc':
        try:
            from authlib.integrations.flask_client import OAuth
            oauth = OAuth()
            client = oauth.register(
                name=f'provider_{provider.id}',
                client_id=cfg.get('client_id'),
                client_secret=cfg.get('client_secret'),
                server_metadata_url=(cfg.get('issuer', '').rstrip('/') + '/.well-known/openid-configuration') if cfg.get('issuer') else None,
                client_kwargs={'scope': 'openid email profile'},
                authorization_endpoint=cfg.get('authorization_endpoint'),
                token_endpoint=cfg.get('token_endpoint'),
                userinfo_endpoint=cfg.get('userinfo_endpoint'),
                jwks_uri=cfg.get('jwks_uri'),
            )
            token = client.authorize_access_token()
            userinfo = token.get('userinfo') or client.userinfo()
        except Exception as e:
            _audit('SSO_CALLBACK_FAILED', success=False, details={'provider_id': provider_id, 'error': str(e)})
            return jsonify({'error': f'Callback failed: {e}'}), 400

        subject = userinfo.get('sub')
        email = userinfo.get('email')
        if not userinfo.get('email_verified', True):
            _audit('SSO_CALLBACK_FAILED', success=False, details={'reason': 'email not verified'})
            return jsonify({'error': 'Email not verified'}), 400

        # link by provider subject or email
        user = None
        # try find by email
        if email:
            user = User.query.filter_by(email=email).first()
        if user is None and policy == 'provision':
            # provision new user
            base_username = (email.split('@')[0] if email else f'sso_{subject}')
            # ensure unique
            username = base_username
            i = 1
            while User.query.filter_by(username=username).first():
                username = f'{base_username}_{i}'
                i += 1
            user = User(
                username=username,
                email=email,
                password_hash=generate_password_hash(secrets.token_urlsafe(16)),
                first_name=userinfo.get('given_name') or base_username,
                last_name=userinfo.get('family_name') or '',
                role_id=_default_role_id(),
                active=True,
            )
            db.session.add(user)
            db.session.commit()
            _audit('SSO_USER_PROVISIONED', user=user, success=True, details={'provider_id': provider_id, 'subject': subject})
        if user is None:
            _audit('SSO_CALLBACK_UNMATCHED', success=False, details={'provider_id': provider_id, 'email': email})
            return jsonify({'error': 'User not allowed'}), 403

        login_user(user)
        session['auth_time'] = utcnow().timestamp()
        session['last_activity'] = utcnow().timestamp()
        _audit('SSO_LOGIN', user=user, success=True, details={'provider_id': provider_id, 'subject': subject})
        return redirect(url_for('pages.page', key='home.dashboard'))

    # SAML handling
    if provider.provider_type == 'saml':
        try:
            from onelogin.saml2.auth import OneLogin_Saml2_Auth
            # Build minimal request dict from Flask request
            req_data = {
                'https': 'on' if request.scheme == 'https' else 'off',
                'http_host': request.host,
                'script_name': request.path,
                'get_data': request.args.copy(),
                'post_data': request.form.copy(),
            }
            settings = {
                'sp': {'entityId': cfg.get('sp_entity_id', 'healthos'), 'assertionConsumerService': {'url': url_for('auth.sso_callback', provider_id=provider.id, _external=True)}},
                'idp': {'entityId': cfg.get('entity_id'), 'singleSignOnService': {'url': cfg.get('sso_url')}, 'x509cert': cfg.get('certificate')},
            }
            auth = OneLogin_Saml2_Auth(req_data, settings)
            auth.process_response()
            errors = auth.get_errors()
            if errors:
                raise RuntimeError(errors)
            if not auth.is_authenticated():
                raise RuntimeError('not authenticated')
            email = auth.get_attribute('email') or auth.get_nameid()
            if isinstance(email, list):
                email = email[0] if email else None
        except Exception as e:
            _audit('SSO_CALLBACK_FAILED', success=False, details={'provider_id': provider_id, 'error': str(e)})
            return jsonify({'error': f'SAML callback failed: {e}'}), 400

        user = User.query.filter_by(email=email).first() if email else None
        if user is None and policy == 'provision' and email:
            username = email.split('@')[0]
            i = 1
            base = username
            while User.query.filter_by(username=username).first():
                username = f'{base}_{i}'
                i += 1
            user = User(username=username, email=email, password_hash=generate_password_hash(secrets.token_urlsafe(16)),
                        first_name=username, last_name='', role_id=_default_role_id(), active=True)
            db.session.add(user)
            db.session.commit()
        if user is None:
            _audit('SSO_CALLBACK_UNMATCHED', success=False, details={'provider_id': provider_id, 'email': email})
            return jsonify({'error': 'User not allowed'}), 403
        login_user(user)
        session['auth_time'] = utcnow().timestamp()
        session['last_activity'] = utcnow().timestamp()
        _audit('SSO_LOGIN', user=user, success=True, details={'provider_id': provider_id})
        return redirect(url_for('pages.page', key='home.dashboard'))

    # LDAP: handled via POST to this callback? Simplified: if POST with username/password
    if provider.provider_type == 'ldap':
        data = _json_or_form()
        username = data.get('username')
        password = data.get('password')
        try:
            import ldap3
            server = ldap3.Server(cfg.get('ldap_server'))
            user_dn = f"{cfg.get('bind_dn_template', '{username}')} ".replace('{username}', username) if False else None
            # simple bind with user DN constructed
            bind_dn = cfg.get('bind_dn_pattern', '{username}').format(username=username, base_dn=cfg.get('ldap_base_dn'))
            conn = ldap3.Connection(server, user=bind_dn, password=password, auto_bind=True)
            # search for email
            conn.search(cfg.get('ldap_base_dn'), f"({cfg.get('subject_attribute','sAMAccountName')}={username})", attributes=['mail', 'cn'])
            email = None
            if conn.entries:
                entry = conn.entries[0]
                email = getattr(entry, 'mail', None)
                if isinstance(email, list):
                    email = email[0] if email else None
            conn.unbind()
        except Exception as e:
            _audit('LDAP_LOGIN_FAILED', username=username, success=False, details={'error': str(e)})
            return jsonify({'error': f'LDAP bind failed: {e}'}), 401

        user = User.query.filter_by(username=username).first()
        if user is None:
            if email:
                user = User.query.filter_by(email=email).first()
        if user is None and policy == 'provision' and (email or username):
            email = email or f'{username}@ldap.local'
            uname = username
            i = 1
            while User.query.filter_by(username=uname).first():
                uname = f'{username}_{i}'
                i += 1
            user = User(username=uname, email=email, password_hash=generate_password_hash(secrets.token_urlsafe(16)),
                        first_name=username, last_name='', role_id=_default_role_id(), active=True)
            db.session.add(user)
            db.session.commit()
        if user is None:
            _audit('LDAP_LOGIN_UNMATCHED', username=username, success=False)
            return jsonify({'error': 'User not allowed'}), 403
        login_user(user)
        session['auth_time'] = utcnow().timestamp()
        session['last_activity'] = utcnow().timestamp()
        _audit('LDAP_LOGIN', user=user, success=True)
        return redirect(url_for('pages.page', key='home.dashboard')) if not request.is_json else jsonify({'redirect': '/q/home.dashboard'})

    return jsonify({'error': 'Unsupported provider type'}), 400


@auth_bp.route('/ldap/login', methods=['POST'])
def ldap_login():
    # convenience: find first ldap provider
    provider = AuthProvider.query.filter_by(provider_type='ldap', enabled=True).first()
    if not provider:
        return jsonify({'error': 'No LDAP provider configured'}), 404
    return sso_callback(provider.id)


def _default_role_id():
    role = Role.query.filter_by(name='Doctor').first() or Role.query.first()
    return role.id if role else None
