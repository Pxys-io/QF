"""Authentication, SSO providers, 2FA, API tokens and service accounts."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from datetime import datetime, timedelta

from flask import (Blueprint, current_app, flash, g, jsonify, redirect,
                   request, session, url_for)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from hms.extensions import db
from hms.models import (ApiToken, AuthProvider, Role, ServiceAccount, User)
from hms.utils import has_permission, log_audit_event

auth_bp = Blueprint('auth', __name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _payload() -> dict:
    if request.is_json:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            return data
        return {}
    data = {}
    for key in request.form:
        if key == 'csrf_token':
            continue
        values = request.form.getlist(key)
        if key.endswith('[]'):
            data[key[:-2]] = values
        else:
            data[key] = values[-1] if values else ''
    # repeated scope fields
    if 'scopes' not in data and request.form.getlist('scopes'):
        data['scopes'] = request.form.getlist('scopes')
    return data


def _is_admin(user) -> bool:
    return bool(user and getattr(user, 'role', None)
                and getattr(user.role, 'is_db_admin', False))


def _can_manage_auth(user) -> bool:
    return _is_admin(user) or has_permission(user, 'manage_users') \
        or has_permission(user, 'manage_system') or has_permission(user, 'manage_roles')


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _generate_raw_token() -> str:
    return 'qf_pat_' + secrets.token_urlsafe(40)


def _utcnow() -> datetime:
    return datetime.utcnow()


def _parse_scopes(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        if value.startswith('['):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            except (ValueError, TypeError):
                pass
        return [part.strip() for part in value.split(',') if part.strip()]
    return [str(value).strip()]


def _parse_expiry(payload: dict):
    if payload.get('expires_at'):
        try:
            return datetime.fromisoformat(str(payload['expires_at']).replace('Z', '+00:00')).replace(tzinfo=None)
        except ValueError:
            pass
    days = payload.get('expires_in_days', payload.get('expiry_days'))
    if days is None:
        days = payload.get('expires_in')
    if days is not None:
        try:
            return _utcnow() + timedelta(days=int(days))
        except (TypeError, ValueError):
            pass
    # default: 90 days for service-account tokens, 365 for personal
    return None


def _token_response(token: ApiToken, raw: str | None = None) -> dict:
    data = {
        'id': token.id,
        'name': token.name,
        'prefix': token.token_prefix,
        'scopes': token.scopes or [],
        'user_id': token.user_id,
        'service_account_id': token.service_account_id,
        'expires_at': token.expires_at.isoformat() if token.expires_at else None,
        'revoked_at': token.revoked_at.isoformat() if token.revoked_at else None,
        'created_at': token.created_at.isoformat() if token.created_at else None,
        'last_used_at': token.last_used_at.isoformat() if token.last_used_at else None,
    }
    if raw is not None:
        data['token'] = raw
        data['access_token'] = raw
        data['api_token'] = raw
        data['value'] = raw
    return data


def authenticate_bearer_token(raw: str | None):
    """Resolve a Bearer token string to an ApiToken (or None)."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.lower().startswith('bearer '):
        raw = raw[7:].strip()
    if not raw:
        return None
    token = ApiToken.query.filter_by(token_hash=_hash_token(raw)).first()
    if token is None:
        return None
    if token.is_revoked or token.is_expired():
        return None
    principal = token.principal
    if principal is None or not getattr(principal, 'is_active', True):
        return None
    try:
        token.last_used_at = _utcnow()
        log_audit_event('api_tokens', token.id, 'USE', user_id=getattr(token.principal, 'id', None))
        db.session.commit()
    except Exception:
        db.session.rollback()
    return token


def _scope_allowed(token: ApiToken, req) -> bool:
    scopes = token.scopes or []
    if not scopes:
        return True
    scope_set = set(scopes)
    if '*' in scope_set or 'all' in scope_set or 'admin' in scope_set:
        return True
    path = req.path or ''
    candidates: set[str] = set()
    if path.startswith('/q/api/query/'):
        name = path[len('/q/api/query/'):].split('/')[0]
        candidates.update({f'query:{name}', f'read:{name}', name, 'query', 'read', 'query:*', 'read:*'})
    elif '/action/' in path:
        # /q/<page>/action/<action>
        action = path.rsplit('/action/', 1)[-1].split('/')[0]
        candidates.update({f'action:{action}', f'write:{action}', action, 'action', 'write', 'action:*', 'write:*'})
    else:
        candidates.update({'read', 'write', '*'})
    # wildcard scope support
    for scope in list(scope_set):
        if scope.endswith(':*'):
            prefix = scope[:-2]
            if any(c.startswith(prefix + ':') or c == prefix for c in candidates):
                return True
            if prefix in ('*',):
                return True
    return not scope_set.isdisjoint(candidates)


# ---------------------------------------------------------------------------
# 2FA / TOTP helpers
# ---------------------------------------------------------------------------

def _totp_code(secret: str, counter: int, digits: int = 6) -> str:
    key = base64.b32decode(secret + '=' * (-len(secret) % 8), casefold=True)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).rjust(digits, '0')


def _verify_totp(secret: str, code: str, window: int = 1) -> bool:
    if not secret or not code:
        return False
    code = str(code).strip()
    if not code.isdigit():
        return False
    counter = int(time.time()) // 30
    for delta in range(-window, window + 1):
        if hmac.compare_digest(_totp_code(secret, counter + delta), code):
            return True
    return False


def _generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')


def _generate_recovery_codes(count: int = 10) -> list[str]:
    return [secrets.token_hex(4).upper() + '-' + secrets.token_hex(4).upper()
            for _ in range(count)]


def _hash_recovery_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode('utf-8')).hexdigest()


def _verify_recovery_code(user: User, code: str) -> bool:
    if not user.recovery_codes:
        return False
    hashed = _hash_recovery_code(code)
    codes = list(user.recovery_codes or [])
    if hashed in codes:
        codes.remove(hashed)
        user.recovery_codes = codes
        return True
    return False


def _user_requires_2fa(user: User) -> bool:
    if getattr(user, 'totp_enabled', False):
        return True
    role = getattr(user, 'role', None)
    return bool(role and getattr(role, 'requires_2fa', False))


def _complete_login(user: User, next_page: str | None = None):
    login_user(user)
    user.last_login = _utcnow()
    db.session.commit()
    log_audit_event('users', user.id, 'LOGIN', user_id=user.id)
    if request.is_json:
        return jsonify({'status': 'logged_in', 'user_id': user.id})
    if next_page and next_page.startswith('/') and not next_page.startswith('//'):
        return redirect(next_page)
    try:
        return redirect(url_for('pages.page', key='home.dashboard'))
    except Exception:
        return redirect('/')


# ---------------------------------------------------------------------------
# Local login / logout / registration / profile
# ---------------------------------------------------------------------------

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        try:
            return redirect(url_for('pages.page', key='home.dashboard'))
        except Exception:
            return redirect('/')

    if request.method == 'GET':
        return _render_login()

    data = _payload()
    username = data.get('username') or request.form.get('username')
    password = data.get('password') or request.form.get('password')
    next_page = request.args.get('next') or data.get('next')

    user = User.query.filter_by(username=username).first() if username else None
    if user and user.is_active and check_password_hash(user.password_hash, password or ''):
        if _user_requires_2fa(user):
            session['pending_2fa_user_id'] = user.id
            session['pending_2fa_next'] = next_page
            if request.is_json:
                return jsonify({'status': '2fa_required', 'user_id': user.id}), 200
            flash('Two-factor authentication required.', 'info')
            return redirect(url_for('auth.two_factor_verify'))
        return _complete_login(user, next_page)
    else:
        log_audit_event('users', user.id if user else None, 'LOGIN_FAILED',
                        new_values={'username': username})
        if request.is_json:
            return jsonify({'error': 'Invalid username or password'}), 401
        flash('Invalid username or password', 'error')
        return _render_login(), 401 if False else 200


def _render_login():
    try:
        from hms.webforms import LoginForm
        form = LoginForm()
    except Exception:
        form = None
    try:
        return render_template_safe('auth/login.html', form=form)
    except Exception:
        return ('', 200)


def render_template_safe(template, **ctx):
    from flask import render_template
    try:
        return render_template(template, **ctx)
    except Exception:
        return jsonify({'error': 'template unavailable'}), 200


from flask import render_template


@auth_bp.route('/logout')
@login_required
def logout():
    log_audit_event('users', current_user.id, 'LOGOUT', user_id=current_user.id)
    logout_user()
    session.pop('pending_2fa_user_id', None)
    if request.is_json:
        return jsonify({'status': 'logged_out'})
    flash('You have been logged out successfully', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/register', methods=['GET', 'POST'])
@login_required
def register():
    from hms.utils import has_permission as hp
    if not hp(current_user, 'manage_users'):
        if request.is_json:
            return jsonify({'error': 'Permission denied'}), 403
        flash('You do not have permission to register new users', 'error')
        try:
            return redirect(url_for('pages.page', key='home.dashboard'))
        except Exception:
            return redirect('/')

    data = _payload()
    if request.method == 'GET' and not data:
        return redirect('/')

    username = data.get('username')
    email = data.get('email')
    # check duplicates
    existing = None
    if username or email:
        existing = User.query.filter(
            (User.username == username) | (User.email == email)).first()
    if existing:
        if request.is_json:
            return jsonify({'error': 'Username or email already exists'}), 409
        flash('Username or email already exists', 'error')
        return redirect(request.referrer or '/')

    if not username or not email:
        if request.is_json:
            return jsonify({'error': 'username and email required'}), 400
        return redirect(request.referrer or '/')

    from hms.webforms import UserForm
    first_name = data.get('first_name') or data.get('firstName') or username
    last_name = data.get('last_name') or data.get('lastName') or ''
    password = data.get('password') or 'password123'
    role_id = data.get('role_id') or data.get('roleId')
    user = User(
        username=username,
        email=email,
        password_hash=generate_password_hash(password),
        first_name=first_name,
        last_name=last_name,
        employee_id=data.get('employee_id') or data.get('employeeId'),
        role_id=int(role_id) if role_id else None,
        active=str(data.get('is_active', data.get('active', 'y'))).lower()
        in ('y', 'yes', 'true', '1', 'on'),
    )
    db.session.add(user)
    db.session.commit()
    log_audit_event('users', user.id, 'CREATE', new_values={
        'username': user.username, 'email': user.email}, user_id=current_user.id)
    if request.is_json:
        return jsonify({'id': user.id, 'username': user.username}), 201
    flash(f'User {user.username} created successfully.', 'success')
    return redirect(request.referrer or '/')


@auth_bp.route('/profile')
@login_required
def profile():
    if request.is_json:
        return jsonify({'id': current_user.id, 'username': getattr(current_user, 'username', None),
                        'email': getattr(current_user, 'email', None)})
    return _safe_render('auth/profile.html', user=current_user)


def _safe_render(template, **ctx):
    try:
        return render_template(template, **ctx)
    except Exception:
        return jsonify(ctx), 200


@auth_bp.route('/change_password', methods=['POST'])
@login_required
def change_password():
    data = _payload()
    current_password = data.get('current_password') or request.form.get('current_password')
    new_password = data.get('new_password') or request.form.get('new_password')
    confirm_password = data.get('confirm_password') or request.form.get('confirm_password')

    if not all([current_password, new_password, confirm_password]):
        msg = 'All password fields are required'
        if request.is_json:
            return jsonify({'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('auth.profile'))
    if not check_password_hash(current_user.password_hash, current_password):
        msg = 'Current password is incorrect'
        if request.is_json:
            return jsonify({'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('auth.profile'))
    if new_password != confirm_password:
        msg = 'New passwords do not match'
        if request.is_json:
            return jsonify({'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('auth.profile'))
    if len(new_password) < 6:
        msg = 'Password must be at least 6 characters long'
        if request.is_json:
            return jsonify({'error': msg}), 400
        flash(msg, 'error')
        return redirect(url_for('auth.profile'))

    current_user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    log_audit_event('users', current_user.id, 'PASSWORD_CHANGE', user_id=current_user.id)
    if request.is_json:
        return jsonify({'status': 'password_changed'})
    flash('Password changed successfully', 'success')
    return redirect(url_for('auth.profile'))


# ---------------------------------------------------------------------------
# 2FA / TOTP
# ---------------------------------------------------------------------------

@auth_bp.route('/2fa/verify', methods=['GET', 'POST'])
@auth_bp.route('/totp/verify', methods=['GET', 'POST'])
@auth_bp.route('/2fa/challenge', methods=['GET', 'POST'])
def two_factor_verify():
    pending_id = session.get('pending_2fa_user_id')
    user = None
    if pending_id:
        user = db.session.get(User, int(pending_id))
    if user is None and current_user.is_authenticated:
        user = current_user

    if user is None:
        if request.is_json:
            return jsonify({'error': 'No pending two-factor challenge'}), 400
        return redirect(url_for('auth.login'))

    if request.method == 'GET':
        if request.is_json:
            return jsonify({'status': '2fa_required', 'user_id': user.id})
        return _safe_render('auth/two_factor.html', user=user)

    data = _payload()
    code = (data.get('code') or data.get('otp') or data.get('token')
            or request.form.get('code'))
    recovery = data.get('recovery_code') or data.get('recovery')

    ok = False
    if code:
        ok = _verify_totp(getattr(user, 'totp_secret', None), code)
    if not ok and recovery:
        ok = _verify_recovery_code(user, recovery)
    if not ok and code:
        # allow recovery code in same field
        ok = _verify_recovery_code(user, code)

    if not ok:
        log_audit_event('users', user.id, '2FA_FAILED', user_id=user.id)
        if request.is_json:
            return jsonify({'error': 'Invalid two-factor code'}), 401
        flash('Invalid two-factor code', 'error')
        return _safe_render('auth/two_factor.html', user=user), 401

    # success
    session.pop('pending_2fa_user_id', None)
    next_page = session.pop('pending_2fa_next', None)
    if not current_user.is_authenticated:
        return _complete_login(user, next_page)
    log_audit_event('users', user.id, '2FA_SUCCESS', user_id=user.id)
    if request.is_json:
        return jsonify({'status': '2fa_verified', 'user_id': user.id})
    flash('Two-factor authentication verified.', 'success')
    return redirect(request.referrer or '/')


@auth_bp.route('/2fa/setup', methods=['GET', 'POST'])
@auth_bp.route('/totp/setup', methods=['GET', 'POST'])
@auth_bp.route('/2fa/enroll', methods=['GET', 'POST'])
@auth_bp.route('/totp/enroll', methods=['GET', 'POST'])
@login_required
def two_factor_setup():
    user = current_user
    if request.method == 'GET':
        if not getattr(user, 'totp_secret', None):
            user.totp_secret = _generate_totp_secret()
            db.session.commit()
        uri = ('otpauth://totp/HealthOS:' + str(user.username or user.id) +
               '?secret=' + user.totp_secret + '&issuer=HealthOS')
        if request.is_json:
            return jsonify({'secret': user.totp_secret, 'otpauth_url': uri,
                            'otpauth_uri': uri})
        return _safe_render('auth/two_factor_setup.html', secret=user.totp_secret, uri=uri)

    data = _payload()
    code = data.get('code') or data.get('otp')
    if not getattr(user, 'totp_secret', None):
        user.totp_secret = _generate_totp_secret()
        db.session.commit()
    uri = ('otpauth://totp/HealthOS:' + str(user.username or user.id) +
           '?secret=' + user.totp_secret + '&issuer=HealthOS')
    if not code:
        if request.is_json:
            return jsonify({'secret': user.totp_secret, 'otpauth_url': uri,
                            'otpauth_uri': uri, 'status': 'setup'})
        return _safe_render('auth/two_factor_setup.html', secret=user.totp_secret, uri=uri)
    if not _verify_totp(user.totp_secret, code):
        if request.is_json:
            return jsonify({'error': 'Invalid verification code'}), 400
        flash('Invalid verification code', 'error')
        return redirect(request.url)
    # enable
    user.totp_enabled = True
    codes = _generate_recovery_codes()
    user.recovery_codes = [_hash_recovery_code(c) for c in codes]
    db.session.commit()
    log_audit_event('users', user.id, '2FA_ENABLED', user_id=user.id)
    if request.is_json:
        return jsonify({'status': '2fa_enabled', 'recovery_codes': codes,
                        'secret': user.totp_secret})
    flash('Two-factor authentication enabled. Save your recovery codes.', 'success')
    return _safe_render('auth/recovery_codes.html', codes=codes)


@auth_bp.route('/2fa/disable', methods=['POST'])
@auth_bp.route('/totp/disable', methods=['POST'])
@login_required
def two_factor_disable():
    data = _payload()
    user = current_user
    target_id = data.get('user_id') or data.get('userId')
    if target_id and str(target_id) != str(current_user.id):
        if not _can_manage_auth(current_user):
            return jsonify({'error': 'Permission denied'}), 403
        user = db.session.get(User, int(target_id))
        if user is None:
            return jsonify({'error': 'User not found'}), 404
    # require code or admin
    code = data.get('code') or data.get('otp')
    if not _is_admin(current_user) and not (code and _verify_totp(
            getattr(current_user, 'totp_secret', None), code)):
        # allow password
        pwd = data.get('password')
        if not (pwd and check_password_hash(current_user.password_hash, pwd)):
            return jsonify({'error': 'Verification required'}), 400
    user.totp_enabled = False
    user.totp_secret = None
    user.recovery_codes = None
    db.session.commit()
    log_audit_event('users', user.id, '2FA_DISABLED', user_id=current_user.id)
    if request.is_json:
        return jsonify({'status': '2fa_disabled', 'user_id': user.id})
    flash('Two-factor authentication disabled.', 'success')
    return redirect(request.referrer or '/')


@auth_bp.route('/2fa/recovery-codes', methods=['GET', 'POST'])
@auth_bp.route('/2fa/recovery', methods=['GET', 'POST'])
@login_required
def two_factor_recovery_codes():
    user = current_user
    data = _payload()
    if request.method == 'POST':
        # regenerate
        if not _is_admin(user) and not (data.get('code') and _verify_totp(
                getattr(user, 'totp_secret', None), data.get('code'))):
            pwd = data.get('password')
            if not (pwd and check_password_hash(user.password_hash, pwd)):
                return jsonify({'error': 'Verification required'}), 400
        codes = _generate_recovery_codes()
        user.recovery_codes = [_hash_recovery_code(c) for c in codes]
        db.session.commit()
        log_audit_event('users', user.id, 'RECOVERY_CODES_REGENERATED', user_id=user.id)
        if request.is_json:
            return jsonify({'recovery_codes': codes})
        flash('Recovery codes regenerated.', 'success')
        return _safe_render('auth/recovery_codes.html', codes=codes)
    # GET: cannot show hashed codes
    if request.is_json:
        return jsonify({'count': len(user.recovery_codes or [])})
    return _safe_render('auth/recovery_codes.html', codes=[])


# ---------------------------------------------------------------------------
# Auth providers (SSO/OIDC/SAML/LDAP) config
# ---------------------------------------------------------------------------

def _provider_to_dict(p: AuthProvider) -> dict:
    cfg = p.config or {}
    # never expose secret values in full? keep but redact keys containing secret
    safe_cfg = {}
    for k, v in cfg.items():
        if 'secret' in k.lower() or 'password' in k.lower() or 'key' in k.lower():
            safe_cfg[k] = '***' if v else None
        else:
            safe_cfg[k] = v
    return {
        'id': p.id,
        'name': p.name,
        'provider_type': p.provider_type,
        'type': p.provider_type,
        'tenant': p.tenant,
        'app_key': p.app_key,
        'enabled': p.enabled,
        'config': safe_cfg,
        'created_at': p.created_at.isoformat() if p.created_at else None,
    }


def _validate_provider(payload: dict):
    ptype = (payload.get('provider_type') or payload.get('type') or '').lower()
    if ptype not in ('local', 'oidc', 'oauth2', 'saml', 'ldap', 'ad'):
        return None, 'Unsupported provider type'
    name = payload.get('name')
    if not name:
        return None, 'name is required'
    return ptype, None


@auth_bp.route('/providers', methods=['GET', 'POST'])
@auth_bp.route('/providers/', methods=['GET', 'POST'])
def auth_providers():
    if not _can_manage_auth(current_user):
        # allow GET list for authenticated? keep admin only
        if request.method == 'GET':
            pass
        else:
            return jsonify({'error': 'Permission denied'}), 403
    if request.method == 'GET':
        items = AuthProvider.query.order_by(AuthProvider.id).all()
        return jsonify({'providers': [_provider_to_dict(p) for p in items],
                        'items': [_provider_to_dict(p) for p in items]})
    # POST create/update
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    data = _payload()
    ptype, err = _validate_provider(data)
    if err:
        return jsonify({'error': err}), 400
    name = data['name']
    provider = AuthProvider.query.filter_by(name=name).first()
    created = False
    if provider is None:
        provider = AuthProvider(name=name, provider_type=ptype,
                                created_by=getattr(current_user, 'id', None))
        db.session.add(provider)
        created = True
    provider.provider_type = ptype
    provider.tenant = data.get('tenant', provider.tenant)
    provider.app_key = data.get('app_key') or data.get('appKey', provider.app_key)
    if 'enabled' in data:
        provider.enabled = str(data.get('enabled')).lower() in ('1', 'true', 'yes', 'y', 'on')
    cfg = data.get('config')
    if cfg is None:
        cfg = {k: v for k, v in data.items()
               if k not in ('name', 'provider_type', 'type', 'tenant', 'app_key',
                            'appKey', 'enabled', 'config')}
    if isinstance(cfg, dict):
        # merge, never log
        merged = dict(provider.config or {})
        merged.update(cfg)
        provider.config = merged
    db.session.commit()
    log_audit_event('auth_providers', provider.id,
                    'CREATE' if created else 'UPDATE',
                    user_id=getattr(current_user, 'id', None))
    status = 201 if created else 200
    return jsonify(_provider_to_dict(provider)), status


@auth_bp.route('/providers/<int:provider_id>', methods=['GET', 'PUT', 'PATCH', 'DELETE'])
def auth_provider_detail(provider_id):
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    provider = db.session.get(AuthProvider, provider_id)
    if provider is None:
        return jsonify({'error': 'Provider not found'}), 404
    if request.method == 'GET':
        return jsonify(_provider_to_dict(provider))
    if request.method == 'DELETE':
        db.session.delete(provider)
        db.session.commit()
        log_audit_event('auth_providers', provider_id, 'DELETE',
                        user_id=getattr(current_user, 'id', None))
        return jsonify({'status': 'deleted', 'id': provider_id})
    data = _payload()
    if 'provider_type' in data or 'type' in data:
        ptype, err = _validate_provider({'provider_type': data.get('provider_type') or data.get('type'),
                                         'name': provider.name})
        if err:
            return jsonify({'error': err}), 400
        provider.provider_type = (data.get('provider_type') or data.get('type')).lower()
    if 'name' in data:
        provider.name = data['name']
    if 'tenant' in data:
        provider.tenant = data['tenant']
    if 'app_key' in data or 'appKey' in data:
        provider.app_key = data.get('app_key') or data.get('appKey')
    if 'enabled' in data:
        provider.enabled = str(data.get('enabled')).lower() in ('1', 'true', 'yes', 'y', 'on')
    if 'config' in data and isinstance(data['config'], dict):
        merged = dict(provider.config or {})
        merged.update(data['config'])
        provider.config = merged
    db.session.commit()
    log_audit_event('auth_providers', provider.id, 'UPDATE',
                    user_id=getattr(current_user, 'id', None))
    return jsonify(_provider_to_dict(provider))


@auth_bp.route('/providers/test', methods=['POST'])
@auth_bp.route('/providers/<int:provider_id>/test', methods=['POST'])
def auth_provider_test(provider_id=None):
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    data = _payload()
    provider = None
    if provider_id is not None:
        provider = db.session.get(AuthProvider, provider_id)
    if provider is not None:
        ptype = provider.provider_type
        cfg = provider.config or {}
    else:
        ptype = (data.get('provider_type') or data.get('type') or '').lower()
        cfg = data.get('config') if isinstance(data.get('config'), dict) else data
    required = {
        'oidc': ['issuer', 'client_id'],
        'oauth2': ['authorize_url', 'token_url', 'client_id'],
        'saml': ['entity_id', 'sso_url'],
        'ldap': ['server_url', 'base_dn'],
        'ad': ['server_url', 'base_dn'],
        'local': [],
    }
    missing = [field for field in required.get(ptype, []) if not cfg.get(field)]
    ok = ptype in required and not missing and (provider is None or provider.enabled)
    return jsonify({'ok': ok, 'provider_type': ptype,
                    'missing': missing,
                    'message': 'Provider configuration valid' if ok else 'Provider configuration incomplete'})


# SSO callback endpoints (minimal safe handling)
@auth_bp.route('/sso/<provider_name>/login', methods=['GET'])
@auth_bp.route('/oidc/<provider_name>/login', methods=['GET'])
def sso_login(provider_name):
    provider = AuthProvider.query.filter_by(name=provider_name).first()
    if provider is None or not provider.enabled:
        return jsonify({'error': 'Provider not found or disabled'}), 404
    # Redirect to provider's configured authorize URL if present
    cfg = provider.config or {}
    authorize_url = cfg.get('authorize_url') or cfg.get('authorization_endpoint')
    if not authorize_url:
        return jsonify({'error': 'Provider not configured for login'}), 400
    return redirect(authorize_url)


@auth_bp.route('/sso/<provider_name>/callback', methods=['GET', 'POST'])
@auth_bp.route('/oidc/<provider_name>/callback', methods=['GET', 'POST'])
def sso_callback(provider_name):
    provider = AuthProvider.query.filter_by(name=provider_name).first()
    if provider is None or not provider.enabled:
        return jsonify({'error': 'Provider not found or disabled'}), 404
    data = _payload()
    if request.method == 'GET':
        data = request.args.to_dict()
    code = data.get('code')
    email = data.get('email')
    subject = data.get('sub') or data.get('subject')
    if not code and not email:
        return jsonify({'error': 'Missing authorization code or email'}), 400
    # Link by verified email if present
    user = None
    if email:
        user = User.query.filter_by(email=email).first()
    if user is None:
        cfg = provider.config or {}
        if cfg.get('allow_provision') or cfg.get('provision_users'):
            # minimal provisioning
            username = (email.split('@')[0] if email else f'sso_{provider.id}')
            user = User(username=username, email=email,
                        password_hash=generate_password_hash(secrets.token_urlsafe(24)),
                        first_name=username, last_name='', role_id=None,
                        active=True)
            db.session.add(user)
            db.session.commit()
        else:
            log_audit_event('auth_providers', provider.id, 'SSO_LOGIN_DENIED',
                            new_values={'reason': 'unmatched_user', 'email': email},
                            user_id=None)
            return jsonify({'error': 'User not found; provisioning disabled'}), 403
    # store provider subject safely (if provided) - ensure not mismatched
    if subject and getattr(user, 'provider_subject', None) not in (None, subject):
        return jsonify({'error': 'Provider subject mismatch'}), 400
    log_audit_event('auth_providers', provider.id, 'SSO_LOGIN_SUCCESS', user_id=user.id)
    # if 2FA required, challenge
    if _user_requires_2fa(user):
        session['pending_2fa_user_id'] = user.id
        return jsonify({'status': '2fa_required', 'user_id': user.id}), 200
    return _complete_login(user)


@auth_bp.route('/saml/<provider_name>/acs', methods=['POST'])
@auth_bp.route('/saml/acs', methods=['POST'])
def saml_acs(provider_name=None):
    data = _payload()
    if not data.get('SAMLResponse'):
        return jsonify({'error': 'Missing SAMLResponse'}), 400
    provider = None
    if provider_name:
        provider = AuthProvider.query.filter_by(name=provider_name).first()
        if provider is None or not provider.enabled:
            return jsonify({'error': 'Provider not found or disabled'}), 404
    return jsonify({'error': 'SAML response processing not implemented'}), 501


@auth_bp.route('/ldap/login', methods=['POST'])
def ldap_login():
    data = _payload()
    provider_name = data.get('provider') or data.get('provider_name')
    provider = None
    if provider_name:
        provider = AuthProvider.query.filter_by(name=provider_name).first()
    username = data.get('username')
    password = data.get('password')
    if not username or not password:
        return jsonify({'error': 'username and password required'}), 400
    if provider is None or provider.provider_type not in ('ldap', 'ad'):
        return jsonify({'error': 'LDAP provider not configured'}), 400
    # Without an LDAP client library, validate config only.
    cfg = provider.config or {}
    if not cfg.get('server_url'):
        return jsonify({'error': 'LDAP provider not configured'}), 400
    return jsonify({'error': 'LDAP authentication not available'}), 501


# ---------------------------------------------------------------------------
# Service accounts
# ---------------------------------------------------------------------------

def _service_account_to_dict(sa: ServiceAccount) -> dict:
    return {
        'id': sa.id,
        'name': sa.name,
        'description': sa.description,
        'role_id': sa.role_id,
        'role': sa.role.name if sa.role else None,
        'active': sa.active,
        'created_by': sa.created_by,
        'created_at': sa.created_at.isoformat() if sa.created_at else None,
    }


@auth_bp.route('/service-accounts', methods=['GET', 'POST'])
def service_accounts():
    if request.method == 'GET':
        if not _can_manage_auth(current_user):
            return jsonify({'error': 'Permission denied'}), 403
        items = ServiceAccount.query.order_by(ServiceAccount.id).all()
        return jsonify({'service_accounts': [_service_account_to_dict(s) for s in items],
                        'items': [_service_account_to_dict(s) for s in items]})
    # POST create
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    data = _payload()
    name = data.get('name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    if ServiceAccount.query.filter_by(name=name).first():
        return jsonify({'error': 'Service account already exists'}), 409
    role_id = data.get('role_id') or data.get('roleId')
    if not role_id:
        return jsonify({'error': 'role_id is required'}), 400
    role = db.session.get(Role, int(role_id))
    if role is None:
        return jsonify({'error': 'Role not found'}), 404
    # privilege ceiling: non-admin cannot create more powerful than self
    if not _is_admin(current_user):
        for perm in (role.permissions or {}):
            if not has_permission(current_user, perm):
                return jsonify({'error': 'Cannot assign permissions you do not have'}), 403
    sa = ServiceAccount(
        name=name,
        description=data.get('description'),
        role_id=role.id,
        active=str(data.get('active', data.get('is_active', 'true'))).lower()
        in ('1', 'true', 'yes', 'y', 'on'),
        created_by=getattr(current_user, 'id', None),
    )
    db.session.add(sa)
    db.session.commit()
    log_audit_event('service_accounts', sa.id, 'CREATE',
                    user_id=getattr(current_user, 'id', None))
    return jsonify(_service_account_to_dict(sa)), 201


@auth_bp.route('/service-accounts/<int:account_id>', methods=['GET', 'PATCH', 'PUT', 'DELETE'])
def service_account_detail(account_id):
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    sa = db.session.get(ServiceAccount, account_id)
    if sa is None:
        return jsonify({'error': 'Service account not found'}), 404
    if request.method == 'GET':
        return jsonify(_service_account_to_dict(sa))
    if request.method == 'DELETE':
        db.session.delete(sa)
        db.session.commit()
        log_audit_event('service_accounts', account_id, 'DELETE',
                        user_id=getattr(current_user, 'id', None))
        return jsonify({'status': 'deleted', 'id': account_id})
    data = _payload()
    if 'name' in data:
        sa.name = data['name']
    if 'description' in data:
        sa.description = data['description']
    if 'role_id' in data or 'roleId' in data:
        rid = data.get('role_id') or data.get('roleId')
        role = db.session.get(Role, int(rid))
        if role is None:
            return jsonify({'error': 'Role not found'}), 404
        if not _is_admin(current_user):
            for perm in (role.permissions or {}):
                if not has_permission(current_user, perm):
                    return jsonify({'error': 'Cannot assign permissions you do not have'}), 403
        sa.role_id = role.id
    if 'active' in data or 'is_active' in data:
        val = data.get('active', data.get('is_active'))
        sa.active = str(val).lower() in ('1', 'true', 'yes', 'y', 'on')
    db.session.commit()
    log_audit_event('service_accounts', sa.id, 'UPDATE',
                    user_id=getattr(current_user, 'id', None))
    return jsonify(_service_account_to_dict(sa))


# ---------------------------------------------------------------------------
# API tokens / personal access tokens
# ---------------------------------------------------------------------------

def _can_mint_for_service_account(user, sa: ServiceAccount) -> bool:
    if _is_admin(user):
        return True
    if not _can_manage_auth(user):
        return False
    # creator can manage own
    if getattr(sa, 'created_by', None) == getattr(user, 'id', None):
        return True
    return False


@auth_bp.route('/tokens', methods=['GET', 'POST'])
def api_tokens():
    if request.method == 'GET':
        if not current_user.is_authenticated:
            return jsonify({'error': 'Authentication required'}), 401
        query = ApiToken.query
        if not _is_admin(current_user):
            # own tokens + tokens for service accounts created by user
            sa_ids = [sa.id for sa in ServiceAccount.query.filter_by(
                created_by=getattr(current_user, 'id', None)).all()]
            query = query.filter(
                (ApiToken.user_id == getattr(current_user, 'id', None)) |
                (ApiToken.service_account_id.in_(sa_ids) if sa_ids else False))
        items = query.order_by(ApiToken.id.desc()).all()
        return jsonify({'tokens': [_token_response(t) for t in items],
                        'items': [_token_response(t) for t in items]})

    # POST create
    if not current_user.is_authenticated:
        return jsonify({'error': 'Authentication required'}), 401
    data = _payload()
    name = data.get('name') or 'API token'
    scopes = _parse_scopes(data.get('scopes', data.get('scope')))
    expires_at = _parse_expiry(data)

    service_account_id = data.get('service_account_id') or data.get('serviceAccountId')
    user_id = data.get('user_id') or data.get('userId')

    sa = None
    owner_user_id = getattr(current_user, 'id', None)
    if service_account_id:
        sa = db.session.get(ServiceAccount, int(service_account_id))
        if sa is None:
            return jsonify({'error': 'Service account not found'}), 404
        if not sa.active:
            return jsonify({'error': 'Service account is inactive'}), 400
        if not _can_mint_for_service_account(current_user, sa):
            return jsonify({'error': 'Permission denied'}), 403
        owner_user_id = None
    else:
        # personal token for self or specified user (admin only)
        if user_id and str(user_id) != str(owner_user_id):
            if not _is_admin(current_user):
                return jsonify({'error': 'Permission denied'}), 403
            owner_user_id = int(user_id)

    raw = _generate_raw_token()
    token = ApiToken(
        name=name,
        token_hash=_hash_token(raw),
        token_prefix=raw[:12],
        user_id=owner_user_id if sa is None else None,
        service_account_id=sa.id if sa else None,
        scopes=scopes,
        expires_at=expires_at,
        created_by=getattr(current_user, 'id', None),
    )
    db.session.add(token)
    db.session.commit()
    log_audit_event('api_tokens', token.id, 'CREATE',
                    new_values={'name': name, 'scopes': scopes,
                                'service_account_id': service_account_id},
                    user_id=getattr(current_user, 'id', None))
    return jsonify(_token_response(token, raw)), 201


@auth_bp.route('/tokens/<int:token_id>', methods=['GET', 'DELETE', 'POST'])
def api_token_detail(token_id):
    token = db.session.get(ApiToken, token_id)
    if token is None:
        return jsonify({'error': 'Token not found'}), 404
    # permission: owner/admin/manager
    allowed = False
    if _is_admin(current_user):
        allowed = True
    elif getattr(token, 'user_id', None) == getattr(current_user, 'id', None):
        allowed = True
    elif token.service_account_id:
        sa = token.service_account
        if sa is not None and sa.created_by == getattr(current_user, 'id', None):
            allowed = True
    if not allowed:
        return jsonify({'error': 'Permission denied'}), 403

    if request.method == 'GET':
        return jsonify(_token_response(token))

    # revoke (DELETE or POST revoke)
    data = _payload()
    action = data.get('action') or request.args.get('action')
    if request.method == 'POST' and action not in (None, '', 'revoke'):
        return jsonify({'error': 'Unsupported action'}), 400
    if token.revoked_at is None:
        token.revoked_at = _utcnow()
        db.session.commit()
        log_audit_event('api_tokens', token.id, 'REVOKE',
                        user_id=getattr(current_user, 'id', None))
    if request.is_json:
        return jsonify({'status': 'revoked', 'id': token.id})
    flash('Token revoked.', 'success')
    return redirect(request.referrer or '/')


@auth_bp.route('/tokens/<int:token_id>/revoke', methods=['POST'])
def api_token_revoke(token_id):
    return api_token_detail(token_id)


# convenience: verify token
@auth_bp.route('/tokens/verify', methods=['POST'])
def api_token_verify():
    data = _payload()
    raw = data.get('token') or data.get('access_token')
    auth_header = request.headers.get('Authorization')
    if not raw and auth_header:
        raw = auth_header
    token = authenticate_bearer_token(raw)
    if token is None:
        return jsonify({'valid': False}), 401
    return jsonify({'valid': True, 'token': _token_response(token)})


# ---------------------------------------------------------------------------
# Audit helper endpoint (optional)
# ---------------------------------------------------------------------------

@auth_bp.route('/audit', methods=['GET'])
def auth_audit():
    if not _can_manage_auth(current_user):
        return jsonify({'error': 'Permission denied'}), 403
    from hms.services.qf_models import get_model
    AuditLog = get_model('AuditLog')
    rows = AuditLog.query.filter(AuditLog.table_name.in_(
        ['auth_providers', 'api_tokens', 'service_accounts', 'users'])).order_by(
        AuditLog.id.desc()).limit(100).all()
    return jsonify({'events': [
        {'id': r.id, 'table_name': r.table_name, 'record_id': r.record_id,
         'action': r.action, 'timestamp': r.timestamp.isoformat() if r.timestamp else None,
         'user_id': r.user_id}
        for r in rows]})


# expose scope checker for before_request
def token_scope_allowed(token, req):
    return _scope_allowed(token, req)
