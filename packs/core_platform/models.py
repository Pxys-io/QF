"""Generic platform ORM mapping (core_admin pack).

Users and roles stay in the auth core; every other generic/admin table lives
here as an external pack so the template core contains only auth, I/O, the QF
engine and the API surface.
"""
from hms.extensions import db
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Numeric
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP

class Catalog(db.Model):
    """Tenant-editable clinical reference list.

    Catalogs are data, not code: allergies, symptoms, risk flags, mobility
    options, nursing libraries and similar vocabularies can be tuned per
    organisation without a deployment.
    """
    __tablename__ = 'catalogs'

    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(String(500))
    scope = Column(String(40), default='clinical', index=True)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    items = db.relationship(
        'CatalogItem', backref='catalog', cascade='all, delete-orphan',
        order_by='CatalogItem.sort_order, CatalogItem.name')


class CatalogItem(db.Model):
    """One entry in a tenant-editable catalog."""
    __tablename__ = 'catalog_items'

    id = Column(Integer, primary_key=True)
    catalog_id = Column(Integer, db.ForeignKey('catalogs.id'), nullable=False,
                        index=True)
    name = Column(String(200), nullable=False)
    code = Column(String(80))
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    extra = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('catalog_id', 'name', name='uq_catalog_item_name'),
    )


class ReportJob(db.Model):
    """Asynchronous report/export job with status and download metadata."""
    __tablename__ = 'report_jobs'

    id = Column(Integer, primary_key=True)
    page_key = Column(String(120), nullable=False, index=True)
    export_key = Column(String(120), nullable=False, index=True)
    format = Column(String(20), default='csv', nullable=False)
    params = Column(JSON)
    status = Column(String(20), default='queued', nullable=False, index=True)
    progress = Column(Integer, default=0)
    message = Column(Text)
    file_path = Column(String(500))
    filename = Column(String(255))
    mimetype = Column(String(120))
    size_bytes = Column(Integer)
    cache_key = Column(String(255))
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    started_at = Column(TIMESTAMP)
    completed_at = Column(TIMESTAMP)
    expires_at = Column(TIMESTAMP)
    error = Column(Text)


class ReportSchedule(db.Model):
    """Scheduled report definition and run cursor."""
    __tablename__ = 'report_schedules'

    id = Column(Integer, primary_key=True)
    page_key = Column(String(120), nullable=False, index=True)
    export_key = Column(String(120), nullable=False)
    cron = Column(String(120), default='daily')
    recipients = Column(JSON)
    format = Column(String(20), default='csv')
    filters = Column(JSON)
    active = Column(Boolean, default=True)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    last_run_at = Column(TIMESTAMP)
    next_run_at = Column(TIMESTAMP)
    last_job_id = Column(Integer, db.ForeignKey('report_jobs.id'))


class ReportDelivery(db.Model):
    """Delivery entry produced by a scheduled report run."""
    __tablename__ = 'report_deliveries'

    id = Column(Integer, primary_key=True)
    schedule_id = Column(Integer, db.ForeignKey('report_schedules.id'), index=True)
    job_id = Column(Integer, db.ForeignKey('report_jobs.id'), index=True)
    recipient = Column(String(255))
    channel = Column(String(40), default='email')
    status = Column(String(20), default='queued')
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    sent_at = Column(TIMESTAMP)
    error = Column(Text)


class ReportCache(db.Model):
    """Materialized/cached report result for expensive reports."""
    __tablename__ = 'report_cache'

    id = Column(Integer, primary_key=True)
    cache_key = Column(String(255), unique=True, nullable=False, index=True)
    page_key = Column(String(120))
    export_key = Column(String(120))
    params = Column(JSON)
    payload = Column(Text)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    expires_at = Column(TIMESTAMP)
    invalidated_at = Column(TIMESTAMP)


class MetaTable(db.Model):
    __tablename__ = 'meta_tables'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    display_name = Column(String(200), nullable=False)
    module_name = Column(String(100), nullable=False)
    description = Column(Text)
    is_active = Column(Boolean, default=True)
    is_system_table = Column(Boolean, default=False)
    audit_enabled = Column(Boolean, default=True)
    soft_delete_enabled = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    
    # Relationships
    fields = db.relationship('MetaField', backref='table', cascade='all, delete-orphan', foreign_keys='MetaField.table_id')

class MetaField(db.Model):
    __tablename__ = 'meta_fields'
    
    id = Column(Integer, primary_key=True)
    table_id = Column(Integer, db.ForeignKey('meta_tables.id', ondelete='CASCADE'), nullable=False)
    name = Column(String(100), nullable=False)
    display_name = Column(String(200), nullable=False)
    field_type = Column(String(50), nullable=False)  # string, integer, float, boolean, date, datetime, text, json, file, foreign_key
    max_length = Column(Integer)
    is_nullable = Column(Boolean, default=True)
    is_unique = Column(Boolean, default=False)
    default_value = Column(Text)
    validation_rules = Column(JSON)
    field_config = Column(JSON)
    display_order = Column(Integer, default=0)
    is_searchable = Column(Boolean, default=True)
    is_visible_in_list = Column(Boolean, default=True)
    is_visible_in_form = Column(Boolean, default=True)
    help_text = Column(Text)
    is_deleted = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    # Relationship configuration
    related_table_id = Column(Integer, db.ForeignKey('meta_tables.id'))
    display_field = Column(String(500))  # Comma-separated field names for dropdown display
    relationship_type = Column(String(20), default='many_to_one')  # many_to_one, one_to_one
    
    # Relationships
    related_table = db.relationship('MetaTable', foreign_keys=[related_table_id])
    
    __table_args__ = (db.UniqueConstraint('table_id', 'name'),)

class MetaRelationship(db.Model):
    __tablename__ = 'meta_relationships'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    source_table_id = Column(Integer, db.ForeignKey('meta_tables.id'))
    target_table_id = Column(Integer, db.ForeignKey('meta_tables.id'))
    relationship_type = Column(String(20), nullable=False)  # one_to_one, one_to_many, many_to_many
    source_field = Column(String(100))
    target_field = Column(String(100))
    cascade_delete = Column(Boolean, default=False)
    is_required = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

# Core Healthcare Models
class SystemSetting(db.Model):
    """Small typed key/value store for operational thresholds."""
    __tablename__ = 'system_settings'

    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, nullable=False, index=True)
    value = Column(Text)
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())


class AuditLog(db.Model):
    __tablename__ = 'audit_logs'
    
    id = Column(Integer, primary_key=True)
    table_name = Column(String(100), nullable=False)
    record_id = Column(Integer, nullable=False)
    action = Column(String(20), nullable=False)  # CREATE, UPDATE, DELETE
    old_values = Column(JSON)
    new_values = Column(JSON)
    user_id = Column(Integer, db.ForeignKey('users.id'))
    timestamp = Column(TIMESTAMP, default=func.current_timestamp())
    ip_address = Column(String(50))
    user_agent = Column(Text)

# Module Management Model
class Module(db.Model):
    __tablename__ = 'modules'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    display_name = Column(String(200), nullable=False)
    description = Column(Text)
    icon = Column(String(50))  # FontAwesome icon class
    color = Column(String(20))  # Module color theme
    is_active = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    updated_by = Column(Integer, db.ForeignKey('users.id'))

# Quick Actions Model
class QuickAction(db.Model):
    __tablename__ = 'quick_actions'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    display_name = Column(String(200), nullable=False)
    icon = Column(String(50), default='fas fa-plus')
    color = Column(String(20), default='primary')
    action_type = Column(String(20), nullable=False)  # route, relative, full
    action_target = Column(String(500), nullable=False)  # route name, path, or URL
    permissions = Column(String(100))  # Required permission
    is_active = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    updated_by = Column(Integer, db.ForeignKey('users.id'))

# Menu Items Model
class MenuItem(db.Model):
    __tablename__ = 'menu_items'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    display_name = Column(String(200), nullable=False)
    icon = Column(String(50), default='fas fa-circle')
    color = Column(String(20), default='primary')
    menu_type = Column(String(20), nullable=False)  # dropdown, link, separator
    action_type = Column(String(20))  # route, relative, full (for link type)
    action_target = Column(String(500))  # route name, path, or URL (for link type)
    parent_id = Column(Integer, db.ForeignKey('menu_items.id'))  # For hierarchical structure
    permissions = Column(String(100))  # Required permission
    is_active = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    
    # Self-referential relationship for parent/child structure
    children = db.relationship('MenuItem', backref=db.backref('parent', remote_side=[id]), cascade='all, delete-orphan')

# Dynamic Forms Models
class FormTemplate(db.Model):
    __tablename__ = 'form_templates'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    display_name = Column(String(200), nullable=False)
    description = Column(Text)
    form_config = Column(JSON, nullable=False)  # Complete form configuration
    table_id = Column(Integer, db.ForeignKey('meta_tables.id'))  # Associated table
    is_active = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)  # Default form for a table
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    
    # Relationships
    table = db.relationship('MetaTable', backref='form_templates')
    fields = db.relationship('FormField', backref='template', cascade='all, delete-orphan')
    sections = db.relationship('FormSection', backref='template', cascade='all, delete-orphan')
    submissions = db.relationship('FormSubmission', backref='template', cascade='all, delete-orphan')

class FormSection(db.Model):
    __tablename__ = 'form_sections'
    
    id = Column(Integer, primary_key=True)
    template_id = Column(Integer, db.ForeignKey('form_templates.id', ondelete='CASCADE'), nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    display_order = Column(Integer, default=0)
    is_collapsible = Column(Boolean, default=False)
    is_collapsed_by_default = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    __table_args__ = (db.UniqueConstraint('template_id', 'name'),)

class FormField(db.Model):
    __tablename__ = 'form_fields'
    __table_args__ = (db.UniqueConstraint('template_id', 'name'), {'extend_existing': True})
    
    id = Column(Integer, primary_key=True)
    template_id = Column(Integer, db.ForeignKey('form_templates.id', ondelete='CASCADE'), nullable=False)
    section_id = Column(Integer, db.ForeignKey('form_sections.id', ondelete='SET NULL'))
    field_type = Column(String(50), nullable=False)  # text, email, number, date, file, dropdown, checkbox, radio, json_subform
    name = Column(String(100), nullable=False)
    label = Column(String(200), nullable=False)
    placeholder = Column(String(200))
    help_text = Column(Text)
    is_required = Column(Boolean, default=False)
    validation_rules = Column(JSON)  # Custom validation rules
    field_config = Column(JSON)  # Field-specific configuration
    table_field_mapping = Column(String(100))  # Maps to table field name
    display_order = Column(Integer, default=0)
    is_visible = Column(Boolean, default=True)
    conditional_logic = Column(JSON)  # Show/hide based on other fields
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    # Relationships
    section = db.relationship('FormSection', backref='fields', foreign_keys=[section_id])
    values = db.relationship('FormFieldValue', backref='field', cascade='all, delete-orphan')



class FormSubmission(db.Model):
    __tablename__ = 'form_submissions'
    
    id = Column(Integer, primary_key=True)
    template_id = Column(Integer, db.ForeignKey('form_templates.id'), nullable=False)
    submission_data = Column(JSON, nullable=False)  # All form data
    submitted_by = Column(Integer, db.ForeignKey('users.id'))
    submitted_at = Column(TIMESTAMP, default=func.current_timestamp())
    status = Column(String(20), default='submitted')  # submitted, processed, archived
    related_record_id = Column(Integer)  # If linked to a table record
    ip_address = Column(String(50))
    user_agent = Column(Text)
    
    # Relationships
    submitter = db.relationship('User', foreign_keys=[submitted_by], backref='form_submissions')
    field_values = db.relationship('FormFieldValue', backref='submission', cascade='all, delete-orphan')

class FormFieldValue(db.Model):
    __tablename__ = 'form_field_values'
    
    id = Column(Integer, primary_key=True)
    submission_id = Column(Integer, db.ForeignKey('form_submissions.id', ondelete='CASCADE'), nullable=False)
    field_id = Column(Integer, db.ForeignKey('form_fields.id', ondelete='CASCADE'), nullable=False)
    value = Column(Text)  # Stored as text, converted based on field type
    file_data = Column(JSON)  # For file uploads (path, size, type, etc.)
    drawing_data = Column(JSON)  # For drawing annotations (SVG paths, coordinates, etc.)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    __table_args__ = (db.UniqueConstraint('submission_id', 'field_id'),)

class FileUpload(db.Model):
    __tablename__ = 'file_uploads'
    
    id = Column(Integer, primary_key=True)
    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_size = Column(Integer, nullable=False)
    file_type = Column(String(100), nullable=False)
    mime_type = Column(String(100), nullable=False)
    file_category = Column(String(50), nullable=False)  # image, video, document, etc.
    uploaded_by = Column(Integer, db.ForeignKey('users.id'))
    form_submission_id = Column(Integer, db.ForeignKey('form_submissions.id'))
    form_field_id = Column(Integer, db.ForeignKey('form_fields.id'))
    is_temporary = Column(Boolean, default=False)  # For temporary uploads before form submission
    file_metadata = Column(JSON)  # Additional file metadata (dimensions, duration, etc.)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    # Relationships
    uploader = db.relationship('User', foreign_keys=[uploaded_by], backref='uploaded_files')
    submission = db.relationship('FormSubmission', foreign_keys=[form_submission_id], backref='uploaded_files')
    field = db.relationship('FormField', foreign_keys=[form_field_id], backref='uploaded_files')

class DrawingAnnotation(db.Model):
    __tablename__ = 'drawing_annotations'
    
    id = Column(Integer, primary_key=True)
    form_submission_id = Column(Integer, db.ForeignKey('form_submissions.id', ondelete='CASCADE'), nullable=False)
    form_field_id = Column(Integer, db.ForeignKey('form_fields.id', ondelete='CASCADE'), nullable=False)
    base_image_id = Column(Integer, db.ForeignKey('file_uploads.id'))  # Reference to base image
    annotation_data = Column(JSON, nullable=False)  # SVG paths, shapes, text annotations
    annotation_svg = Column(Text)  # Complete SVG markup for the annotation
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    
    # Relationships
    submission = db.relationship('FormSubmission', foreign_keys=[form_submission_id], backref='drawing_annotations')
    field = db.relationship('FormField', foreign_keys=[form_field_id], backref='drawing_annotations')
    base_image = db.relationship('FileUpload', foreign_keys=[base_image_id], backref='annotations')
    creator = db.relationship('User', foreign_keys=[created_by], backref='created_annotations')


# --- Qrokflow workflow engine -------------------------------------------------

class WorkflowDefinition(db.Model):
    """Versioned workflow definition loaded from YAML.

    A definition is immutable after publish. Instances pin key and version.
    """
    __tablename__ = 'workflow_definitions'

    id = Column(Integer, primary_key=True)
    key = Column(String(120), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    status = Column(String(20), nullable=False, default='draft', index=True)
    definition = Column(JSON, nullable=False)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    __table_args__ = (db.UniqueConstraint('key', 'version', name='uq_workflow_key_version'),)

    creator = db.relationship('User', foreign_keys=[created_by])

    @property
    def patient(self):
        from hms.services.qf_models import get_model
        model = get_model('Patient')
        return db.session.get(model, self.patient_id) if model and self.patient_id else None

    @property
    def encounter(self):
        from hms.services.qf_models import get_model
        model = get_model('Encounter')
        return db.session.get(model, self.encounter_id) if model and self.encounter_id else None


class WorkflowInstance(db.Model):
    """One running case of a workflow definition."""
    __tablename__ = 'workflow_instances'

    id = Column(Integer, primary_key=True)
    definition_id = Column(Integer, db.ForeignKey('workflow_definitions.id'), nullable=False, index=True)
    workflow_key = Column(String(120), nullable=False, index=True)
    workflow_version = Column(Integer, nullable=False)
    patient_id = Column(Integer, index=True)
    encounter_id = Column(Integer, index=True)
    subject_type = Column(String(60), nullable=False, default='patient')
    subject_id = Column(Integer)
    status = Column(String(20), nullable=False, default='active', index=True)
    current_step = Column(String(120))
    context = Column(JSON)
    revision = Column(Integer, nullable=False, default=1)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    definition = db.relationship('WorkflowDefinition', backref='instances')
    creator = db.relationship('User', foreign_keys=[created_by])
    tasks = db.relationship('WorkflowTask', back_populates='instance',
                            cascade='all, delete-orphan', order_by='WorkflowTask.id')
    events = db.relationship('WorkflowEvent', back_populates='instance',
                             cascade='all, delete-orphan', order_by='WorkflowEvent.id')


class WorkflowTask(db.Model):
    """A human task created by a workflow step."""
    __tablename__ = 'workflow_tasks'

    id = Column(Integer, primary_key=True)
    instance_id = Column(Integer, db.ForeignKey('workflow_instances.id'), nullable=False, index=True)
    step_key = Column(String(120), nullable=False)
    title = Column(String(200), nullable=False)
    role = Column(String(100))
    status = Column(String(20), nullable=False, default='pending', index=True)
    assigned_to = Column(Integer, db.ForeignKey('users.id'))
    url = Column(String(500))
    instructions = Column(Text)
    data = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    completed_at = Column(TIMESTAMP)
    completed_by = Column(Integer, db.ForeignKey('users.id'))

    instance = db.relationship('WorkflowInstance', back_populates='tasks')
    assignee = db.relationship('User', foreign_keys=[assigned_to])
    completer = db.relationship('User', foreign_keys=[completed_by])



class WorkflowEvent(db.Model):
    """Immutable workflow timeline event."""
    __tablename__ = 'workflow_events'

    id = Column(Integer, primary_key=True)
    instance_id = Column(Integer, db.ForeignKey('workflow_instances.id'), nullable=False, index=True)
    event_type = Column(String(60), nullable=False)
    from_step = Column(String(120))
    to_step = Column(String(120))
    actor_id = Column(Integer, db.ForeignKey('users.id'))
    payload = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    instance = db.relationship('WorkflowInstance', back_populates='events')
    actor = db.relationship('User', foreign_keys=[actor_id])


# --- Qrokflow widgets and attachments ----------------------------------------

class QrokflowWidget(db.Model):
    """Reusable custom UI widget authored in the Qrokflow builder."""
    __tablename__ = 'qrokflow_widgets'

    id = Column(Integer, primary_key=True)
    key = Column(String(120), nullable=False, unique=True, index=True)
    name = Column(String(200), nullable=False)
    category = Column(String(80), default='general', index=True)
    description = Column(Text)
    status = Column(String(20), nullable=False, default='draft', index=True)
    html_template = Column(Text, nullable=False, default='')
    css = Column(Text, nullable=False, default='')
    js = Column(Text, nullable=False, default='')
    preview_data = Column(JSON)
    height = Column(Integer, default=320)
    csp = Column(Text)
    assets = Column(JSON)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    creator = db.relationship('User', foreign_keys=[created_by])


class WorkflowAttachment(db.Model):
    """A file uploaded by a Qrokflow task widget."""
    __tablename__ = 'workflow_attachments'

    id = Column(Integer, primary_key=True)
    instance_id = Column(Integer, db.ForeignKey('workflow_instances.id'), nullable=False, index=True)
    task_id = Column(Integer, db.ForeignKey('workflow_tasks.id'), index=True)
    field_name = Column(String(120), nullable=False)
    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_size = Column(Integer, nullable=False, default=0)
    mime_type = Column(String(120))
    file_category = Column(String(50), default='other')
    file_metadata = Column(JSON)
    uploaded_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    instance = db.relationship('WorkflowInstance', foreign_keys=[instance_id])
    task = db.relationship('WorkflowTask', foreign_keys=[task_id])
    uploader = db.relationship('User', foreign_keys=[uploaded_by])


class QrokflowPage(db.Model):
    """Versioned page, tab and view definition."""
    __tablename__ = 'qrokflow_pages'

    id = Column(Integer, primary_key=True)
    key = Column(String(120), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    status = Column(String(20), nullable=False, default='draft', index=True)
    definition = Column(JSON, nullable=False)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    __table_args__ = (db.UniqueConstraint('key', 'version', name='uq_qrokflow_page_key_version'),)
    creator = db.relationship('User', foreign_keys=[created_by])
