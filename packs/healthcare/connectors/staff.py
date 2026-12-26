"""Staff and role Qrokflow commands."""
from __future__ import annotations

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import Role, User
from hms.utils import has_permission, log_audit_event
from werkzeug.security import generate_password_hash
from hms.capabilities.registry import domain_command


def _require(actor, name):
    if not actor or not has_permission(actor, name):
        raise WorkflowError('You do not have permission to administer staff accounts.')


@domain_command('domain.system', 'staff.user.create')
def create_user(context, data):
    actor = context.get('actor')
    _require(actor, 'create_user')
    if not has_permission(actor, 'manage_roles'):
        raise WorkflowError('Role assignment requires manage_roles.')
    username = (data.get('username') or '').strip()
    email = (data.get('email') or '').strip()
    if not username or not email:
        raise WorkflowError('Username and email are required.')
    if not data.get('role_id'):
        raise WorkflowError('Role is required.')
    if User.query.filter((User.username == username) | (User.email == email)).first():
        raise WorkflowError('Username or email already exists.')
    user = User(
        username=username,
        email=email,
        first_name=data.get('first_name'),
        last_name=data.get('last_name'),
        employee_id=data.get('employee_id') or None,
        role_id=int(data['role_id']),
        department_id=(int(data['clinic_id'])
                       if data.get('clinic_id') not in (None, '', '0') else None),
        doctor_level=data.get('doctor_level') or None,
        active=str(data.get('is_active', 'y')).lower() in ('y', 'yes', 'true', '1', 'on'),
        password_hash=generate_password_hash(data.get('password') or 'password123'),
    )
    db.session.add(user)
    db.session.flush()
    log_audit_event('users', user.id, 'CREATE',
                    new_values={'username': user.username, 'email': user.email},
                    user_id=getattr(actor, 'id', None))
    return {'user_id': user.id, 'message': 'User created successfully.'}


@domain_command('domain.system', 'staff.user.update')
def update_user(context, data):
    actor = context.get('actor')
    _require(actor, 'edit_user')
    user = db.session.get(User, int(data.get('user_id') or 0))
    if user is None:
        raise WorkflowError('User not found.')
    username = (data.get('username') or '').strip()
    email = (data.get('email') or '').strip()
    conflict = User.query.filter(
        User.id != user.id,
        (User.username == username) | (User.email == email)).first()
    if conflict:
        raise WorkflowError('Username or email already exists.')
    old = {'username': user.username, 'email': user.email, 'role_id': user.role_id,
           'is_active': user.active}
    user.username = username
    user.email = email
    user.first_name = data.get('first_name')
    user.last_name = data.get('last_name')
    user.employee_id = data.get('employee_id') or None
    # Role assignment and account status are separate permissions: an edit_user
    # role must not be able to escalate a user or re-activate an account.
    if data.get('role_id') and has_permission(actor, 'manage_roles'):
        user.role_id = int(data['role_id'])
    user.department_id = (int(data['clinic_id'])
                          if data.get('clinic_id') not in (None, '', '0') else None)
    user.doctor_level = data.get('doctor_level') or None
    if 'is_active' in data and has_permission(actor, 'manage_user_status'):
        user.active = str(data.get('is_active')).lower() in ('y', 'yes', 'true', '1', 'on')
    log_audit_event('users', user.id, 'UPDATE', old_values=old,
                    new_values={'username': user.username, 'email': user.email,
                                'role_id': user.role_id, 'is_active': user.active},
                    user_id=getattr(actor, 'id', None))
    return {'user_id': user.id, 'message': 'User information updated successfully.'}


@domain_command('domain.system', 'staff.user.reset_password')
def reset_password(context, data):
    actor = context.get('actor')
    _require(actor, 'reset_password')
    user = db.session.get(User, int(data.get('user_id') or 0))
    if user is None:
        raise WorkflowError('User not found.')
    new_password = data.get('password') or 'temp123'
    user.password_hash = generate_password_hash(new_password)
    log_audit_event('users', user.id, 'PASSWORD_RESET',
                    user_id=getattr(actor, 'id', None))
    return {'user_id': user.id,
            'message': f'Password reset for {user.username}. New password: {new_password}'}


@domain_command('domain.system', 'staff.user.toggle_status')
def toggle_status(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_user_status')
    user = db.session.get(User, int(data.get('user_id') or 0))
    if user is None:
        raise WorkflowError('User not found.')
    if user.role and user.role.name.lower() == 'admin' and user.active:
        active_admins = User.query.join(Role).filter(
            db.func.lower(Role.name) == 'admin', User.active.is_(True)).count()
        if active_admins <= 1:
            raise WorkflowError('Cannot deactivate the last admin user.')
    old_status = user.active
    user.active = not user.active
    log_audit_event('users', user.id, 'ACTIVATE' if user.active else 'DEACTIVATE',
                    old_values={'is_active': old_status},
                    new_values={'is_active': user.active},
                    user_id=getattr(actor, 'id', None))
    return {'user_id': user.id,
            'message': f'User {user.username} has been '
                       f'{"activated" if user.active else "deactivated"}.'}
