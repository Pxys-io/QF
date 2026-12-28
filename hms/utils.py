from datetime import datetime
import random
import string
from flask import request, has_request_context
from hms.extensions import db
import logging

def generate_invoice_number():
    """Generate a unique invoice number (timestamp + random suffix)."""
    now = datetime.now()
    suffix = ''.join(random.choices(string.digits, k=4))
    return (f"INV{now.year}{now.month:02d}{now.day:02d}"
            f"{now.hour:02d}{now.minute:02d}{now.second:02d}{now.microsecond // 1000:03d}{suffix}")


def generate_receipt_number():
    """Generate a unique receipt number for payments and deposits."""
    now = datetime.now()
    suffix = ''.join(random.choices(string.digits, k=4))
    return (f"RCP{now.year}{now.month:02d}{now.day:02d}"
            f"{now.hour:02d}{now.minute:02d}{now.second:02d}"
            f"{now.microsecond // 1000:03d}{suffix}")

def allowed_file(filename):
    """Check if file extension is allowed"""
    ALLOWED_EXTENSIONS = {'txt', 'pdf', 'png', 'jpg', 'jpeg', 'gif', 'doc', 'docx', 'xls', 'xlsx'}
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def save_uploaded_file(file, folder='general'):
    """Save uploaded file to R2 and return object key"""
    if file and allowed_file(file.filename):
        from hms.services.storage import save_uploaded_file as r2_save_file

        # Use the R2 save function directly
        file_info = r2_save_file(file, field_config=None)
        if file_info:
            # Return the R2 object key
            return file_info['file_path']

    return None

def log_audit_event(table_name, record_id, action, old_values=None, new_values=None, user_id=None, tenant_id=None):
    from hms.services.qf_models import get_model
    AuditLog = get_model('AuditLog')
    """Log an audit event"""
    try:
        resolved_tenant_id = tenant_id
        if resolved_tenant_id is None:
            try:
                from hms.services.qf_tenancy import scoped_tenant_id
                resolved_tenant_id = scoped_tenant_id()
            except Exception:
                resolved_tenant_id = None
        if resolved_tenant_id is None and user_id is not None:
            try:
                User = get_model('User')
                u = db.session.get(User, int(user_id)) if User else None
                resolved_tenant_id = getattr(u, 'tenant_id', None)
            except Exception:
                resolved_tenant_id = None
        audit_kwargs = dict(
            table_name=table_name,
            record_id=record_id,
            action=action,
            old_values=_json_safe(old_values),
            new_values=_json_safe(new_values),
            user_id=user_id,
            ip_address=request.remote_addr if has_request_context() else None,
            user_agent=(request.headers.get('User-Agent')
                        if has_request_context() else None)
        )
        if resolved_tenant_id is not None and hasattr(AuditLog, 'tenant_id'):
            audit_kwargs['tenant_id'] = resolved_tenant_id
        audit_log = AuditLog(**audit_kwargs)
        db.session.add(audit_log)
        db.session.commit()
    except Exception as e:
        logging.error(f"Failed to log audit event: {e}")
        db.session.rollback()

def get_user_permissions(user):
    """Get user permissions based on role"""
    if not user or not user.role:
        return {}

    return user.role.permissions or {}

def has_permission(user, permission_name, table_name=None, module_name=None):
    """Check if user has specific permission"""
    if not user or not user.role:
        return False

    role = user.role

    # DB Admin has all permissions
    if getattr(role, 'is_db_admin', False):
        return True

    # Check general permissions (handle missing permissions gracefully)
    permissions = getattr(role, 'permissions', None) or {}
    if permissions.get(permission_name):
        return True

    # Check table-specific permissions (handle missing table_permissions gracefully)
    if table_name:
        table_permissions = getattr(role, 'table_permissions', None) or {}
        table_perms = table_permissions.get(table_name, {})
        if table_perms.get(permission_name):
            return True

    # Check module-specific permissions (handle missing module_permissions gracefully)
    if module_name:
        module_permissions = getattr(role, 'module_permissions', None) or {}
        module_perms = module_permissions.get(module_name, {})
        if module_perms.get(permission_name):
            return True

    return False

def has_table_permission(user, table_name, permission):
    """Check if user has permission for a specific table"""
    return has_permission(user, permission, table_name=table_name)

def has_module_permission(user, module_name, permission):
    """Check if user has permission for a specific module"""
    return has_permission(user, permission, module_name=module_name)

def can_approve_submission(user, form_template):
    """Check if user can approve form submissions"""
    if not user or not user.role:
        return False

    # DB admins can approve everything
    if hasattr(user.role, 'is_db_admin') and user.role.is_db_admin:
        return True

    # Check if user has general approval permission
    if has_permission(user, 'approve_submissions'):
        return True

    # Check table-specific approval permission
    if form_template.table_id:
        from hms.models import MetaTable
        table = MetaTable.query.get(form_template.table_id)
        if table:
            return has_table_permission(user, table.name, 'approve_submissions')

    return False

def format_currency(amount):
    """Format amount as currency"""
    if amount is None:
        return "$0.00"
    return f"${amount:,.2f}"

def format_date(date_obj, format_str='%Y-%m-%d'):
    """Format date object as string"""
    if not date_obj:
        return ""
    return date_obj.strftime(format_str)

def format_datetime(datetime_obj, format_str='%Y-%m-%d %H:%M'):
    """Format datetime object as string"""
    if not datetime_obj:
        return ""
    return datetime_obj.strftime(format_str)

def get_age_from_dob(date_of_birth):
    """Calculate age from date of birth"""
    if not date_of_birth:
        return None

    today = datetime.now().date()
    age = today.year - date_of_birth.year

    # Adjust if birthday hasn't occurred this year
    if today.month < date_of_birth.month or (today.month == date_of_birth.month and today.day < date_of_birth.day):
        age -= 1

    return age

def paginate_query(query, page=1, per_page=20):
    """Paginate a SQLAlchemy query"""
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()

    has_prev = page > 1
    has_next = (page * per_page) < total

    return {
        'items': items,
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': (total + per_page - 1) // per_page,
        'has_prev': has_prev,
        'has_next': has_next,
        'prev_page': page - 1 if has_prev else None,
        'next_page': page + 1 if has_next else None
    }

def _json_safe(value):
    """Recursively convert values into something the JSON column can store."""
    from decimal import Decimal
    from datetime import date as _date, datetime as _datetime

    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (_datetime, _date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _has_repeated_digits(value: str) -> bool:
    """More than two equal digits in a row is confusing on a wristband."""
    return any(value[index] == value[index + 1] == value[index + 2]
               for index in range(len(value) - 2))


def generate_patient_number():
    """Issue the next sequential MRN without repeated-digit confusion.

    Numbers are never reused: the sequence starts above the highest numeric
    number already issued and skips values with three equal digits in a row.
    """
    from hms.services.qf_models import get_model
    Patient = get_model('Patient')
    from hms.services.qf_settings import get_int

    first = get_int('mrn_first_number', 80000000)
    digits = max(get_int('mrn_digits', 8), 4)
    highest = first - 1
    for (number,) in (db.session.query(Patient.patient_number)
                      .filter(Patient.patient_number.like('PT%')).all()):
        try:
            highest = max(highest, int(str(number)[2:]))
        except (TypeError, ValueError):
            continue
    candidate = max(first, highest + 1)
    while True:
        formatted = str(candidate).zfill(digits)
        if not _has_repeated_digits(formatted):
            number = f'PT{formatted}'
            if Patient.query.filter_by(patient_number=number).first() is None:
                return number
        candidate += 1


def patient_display_name(patient, actor=None) -> str:
    """Single place for rendering a patient's display name."""
    if patient is None:
        return '—'
    return f'{patient.first_name} {patient.last_name}'


def get_field_choices(field_name, table_name=None):
    """Get choices for select fields based on field name and context"""
    choices = []

    if field_name == 'gender':
        choices = [('M', 'Male'), ('F', 'Female'), ('O', 'Other')]
    elif field_name == 'status':
        if table_name == 'appointments':
            choices = [
                ('scheduled', 'Scheduled'),
                ('confirmed', 'Confirmed'),
                ('in_progress', 'In Progress'),
                ('completed', 'Completed'),
                ('cancelled', 'Cancelled'),
                ('no_show', 'No Show')
            ]
        elif table_name == 'laboratory_tests':
            choices = [
                ('pending', 'Pending'),
                ('in_progress', 'In Progress'),
                ('completed', 'Completed'),
                ('cancelled', 'Cancelled')
            ]
        elif table_name == 'billing':
            choices = [
                ('pending', 'Pending'),
                ('partial', 'Partially Paid'),
                ('paid', 'Paid'),
                ('overdue', 'Overdue'),
                ('cancelled', 'Cancelled')
            ]
    elif field_name == 'appointment_type':
        choices = [
            ('consultation', 'Consultation'),
            ('follow_up', 'Follow Up'),
            ('routine_checkup', 'Routine Checkup'),
            ('emergency', 'Emergency'),
            ('specialist', 'Specialist'),
            ('procedure', 'Procedure')
        ]
    elif field_name == 'priority':
        choices = [
            ('routine', 'Routine'),
            ('urgent', 'Urgent'),
            ('stat', 'STAT'),
            ('scheduled', 'Scheduled')
        ]

    return choices

def export_to_csv(data, filename, field_names=None):
    """Export data to CSV format"""
    import csv
    import io

    output = io.StringIO()

    if data and field_names:
        writer = csv.DictWriter(output, fieldnames=field_names)
        writer.writeheader()

        for item in data:
            row = {}
            for field in field_names:
                value = getattr(item, field, '') if hasattr(item, field) else item.get(field, '')
                if value is None:
                    value = ''
                elif isinstance(value, datetime):
                    value = format_datetime(value)
                elif isinstance(value, dict):
                    value = str(value)
                row[field] = value
            writer.writerow(row)

    output.seek(0)
    return output.getvalue()