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
        from hms.services.qf_tenancy import _get_tenant_by_slug, _single_active_tenant, tenant_owned
        tenant_slug = (request.form.get('tenant') or request.args.get('tenant') or '').strip()
        tenant = _get_tenant_by_slug(tenant_slug) if tenant_slug else None
        q = User.query.filter_by(username=form.username.data)
        if tenant is not None:
            q = q.filter_by(tenant_id=tenant.id)
        elif tenant_owned(User):
            # No explicit tenant: if only one active tenant exists, scope to it.
            only = _single_active_tenant()
            if only is not None:
                q = q.filter((User.tenant_id == only.id) | (User.tenant_id.is_(None)))
            else:
                # ambiguous across tenants
                matches = q.count()
                if matches > 1:
                    flash('Please specify your tenant to sign in.', 'error')
                    return render_template('auth/login.html', form=form)
        user = q.first()
        
        if user and user.is_active and check_password_hash(user.password_hash, form.password.data):
            # Bind tenant context for this login.
            try:
                if getattr(user, 'tenant_id', None):
                    from hms.services.qf_tenancy import tenant_context
                    # context not needed beyond this request; user carries tenant_id
                    pass
            except Exception:
                pass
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
        from hms.services.qf_tenancy import current_tenant_id, tenant_owned
        tid = current_tenant_id(current_user)
        # Check if username or email already exists within tenant
        q = User.query.filter(
            (User.username == form.username.data) | 
            (User.email == form.email.data)
        )
        if tenant_owned(User) and tid is not None:
            q = q.filter(User.tenant_id == tid)
        existing_user = q.first()
        
        if existing_user:
            flash('Username or email already exists', 'error')
            return render_template('auth/register.html', form=form)

        # Ensure assigned role belongs to same tenant.
        role_id = form.role_id.data
        if role_id and tid is not None:
            from hms.models import Role
            role = db.session.get(Role, int(role_id))
            if role is None or (tenant_owned(Role) and getattr(role, 'tenant_id', None) not in (None, tid)):
                flash('Selected role is not available for this tenant.', 'error')
                return render_template('auth/register.html', form=form)
        
        # Create new user
        user = User(
            username=form.username.data,
            email=form.email.data,
            password_hash=generate_password_hash('password123'),  # Default password
            first_name=form.first_name.data,
            last_name=form.last_name.data,
            employee_id=form.employee_id.data,
            role_id=role_id,
            active=form.is_active.data,
            tenant_id=tid,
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
