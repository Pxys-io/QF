
from hms.extensions import db

def _Model(name):
    from hms.services.qf_models import get_model
    model = get_model(name)
    if model is None:
        raise RuntimeError(f'ORM model {name!r} is not loaded.')
    return model
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Float, Numeric, Table, inspect
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP
import logging

# Cache generated model classes per table + field signature. Rebuilding a
# declarative class on every request triggers SQLAlchemy registry warnings and
# wastes time.
_MODEL_CACHE = {}


def _model_signature(meta_table):
    return (
        meta_table.name,
        bool(meta_table.audit_enabled),
        bool(meta_table.soft_delete_enabled),
        tuple(
            (f.name, f.field_type, f.max_length, f.is_nullable, f.is_unique,
             f.default_value, bool(getattr(f, 'is_deleted', False)))
            for f in sorted(meta_table.fields, key=lambda x: (x.display_order or 0, x.name))
        ),
    )


def clear_dynamic_model_cache(table_name=None):
    if table_name is None:
        _MODEL_CACHE.clear()
    else:
        for key in list(_MODEL_CACHE):
            if key[0] == table_name:
                _MODEL_CACHE.pop(key, None)


def get_sqlalchemy_type(field_type, max_length=None):
    """Convert meta field type to SQLAlchemy column type"""
    type_mapping = {
        'string': String(max_length or 255),
        'integer': Integer,
        'float': Float,
        'boolean': Boolean,
        'date': Date,
        'datetime': TIMESTAMP,
        'text': Text,
        'json': JSON,
        'decimal': Numeric(12, 2),
        'file': String(500),
        'image': String(500),
        'video': String(500),
        'drawing_annotation': JSON,
        'foreign_key': Integer,
        'number': Integer,
        'email': String(255),
        'url': String(500),
        'phone': String(30),
        'password': String(255),
    }
    return type_mapping.get(field_type, String(255))

def create_dynamic_model(meta_table):
    """Create (or reuse) a SQLAlchemy model class from a meta table definition."""
    if not meta_table or not meta_table.fields:
        return None

    cache_key = _model_signature(meta_table)
    if cache_key in _MODEL_CACHE:
        return _MODEL_CACHE[cache_key]
    
    # Check which columns actually exist in the physical table
    try:
        inspector = inspect(db.engine)
        existing_columns = set()
        if inspector.has_table(meta_table.name):
            columns_info = inspector.get_columns(meta_table.name)
            existing_columns = {col['name'] for col in columns_info}
    except Exception as e:
        logging.error(f"Error inspecting table {meta_table.name}: {e}")
        existing_columns = set()
    
    # Define the base attributes for the model
    attrs = {
        '__tablename__': meta_table.name,
        '__table_args__': {'extend_existing': True},
        'id': Column(Integer, primary_key=True)
    }

    from hms.extensions import TenantOwned
    bases = (TenantOwned, db.Model) if 'tenant_id' in existing_columns else (db.Model,)
    
    # Add audit fields only if they exist in the physical table
    if meta_table.audit_enabled:
        if 'created_at' in existing_columns:
            attrs['created_at'] = Column(TIMESTAMP, default=func.current_timestamp())
        if 'updated_at' in existing_columns:
            attrs['updated_at'] = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
        if 'created_by' in existing_columns:
            attrs['created_by'] = Column(Integer, db.ForeignKey('users.id'))
        if 'updated_by' in existing_columns:
            attrs['updated_by'] = Column(Integer, db.ForeignKey('users.id'))
    
    # Add soft delete fields only if they exist in the physical table
    if meta_table.soft_delete_enabled:
        if 'is_deleted' in existing_columns:
            attrs['is_deleted'] = Column(Boolean, default=False)
        if 'deleted_at' in existing_columns:
            attrs['deleted_at'] = Column(TIMESTAMP)
        if 'deleted_by' in existing_columns:
            attrs['deleted_by'] = Column(Integer, db.ForeignKey('users.id'))
    
    # Add custom fields from meta_fields, filtering out deleted fields
    for field in meta_table.fields:
        if field.name in ['id', 'tenant_id', 'created_at', 'updated_at', 'created_by', 'updated_by', 'is_deleted', 'deleted_at', 'deleted_by']:
            continue  # Skip system fields
        
        # Skip logically deleted fields
        if getattr(field, 'is_deleted', False):
            continue
        
        # Only add field if it exists in the physical table
        if not existing_columns or field.name in existing_columns:
            column_type = get_sqlalchemy_type(field.field_type, field.max_length)
            column_kwargs = {
                'nullable': field.is_nullable,
                'unique': field.is_unique
            }
            
            if field.default_value:
                column_kwargs['default'] = field.default_value
            
            attrs[field.name] = Column(column_type, **column_kwargs)
    
    # Create the model class. Give the registry a signature-specific module
    # name so rebuilding the class after a schema change does not collide.
    class_name = ''.join(part.capitalize() for part in meta_table.name.split('_'))
    attrs['__module__'] = f"dynamic_models.dyn_{meta_table.name}_{abs(hash(cache_key)) % 1000000}"
    model_class = type(class_name, bases, attrs)
    _MODEL_CACHE[cache_key] = model_class

    return model_class

def migrate_table_structure(meta_table):
    """Migrate physical table to match meta table definition"""
    try:
        from sqlalchemy import text
        inspector = inspect(db.engine)
        table_name = meta_table.name
        
        # Get current physical table structure
        physical_columns = {}
        if inspector.has_table(table_name):
            columns_info = inspector.get_columns(table_name)
            physical_columns = {col['name']: col for col in columns_info}
        
        # Get desired structure from meta fields
        desired_columns = {
            'id': {'type': 'INTEGER', 'nullable': False, 'primary_key': True},
            'tenant_id': {'type': 'INTEGER', 'nullable': False, 'default': 1},
        }
        
        # Add audit fields if enabled
        if meta_table.audit_enabled:
            desired_columns.update({
                'created_at': {'type': 'TIMESTAMP', 'nullable': True, 'default': 'NOW()'},
                'updated_at': {'type': 'TIMESTAMP', 'nullable': True, 'default': 'NOW()'},
                'created_by': {'type': 'INTEGER', 'nullable': True},
                'updated_by': {'type': 'INTEGER', 'nullable': True}
            })
        
        # Add soft delete fields if enabled
        if meta_table.soft_delete_enabled:
            desired_columns.update({
                'is_deleted': {'type': 'BOOLEAN', 'nullable': True, 'default': 'FALSE'},
                'deleted_at': {'type': 'TIMESTAMP', 'nullable': True},
                'deleted_by': {'type': 'INTEGER', 'nullable': True}
            })
        
        # Add custom fields (only non-deleted ones)
        for field in meta_table.fields:
            if getattr(field, 'is_deleted', False):
                continue  # Skip logically deleted fields
                
            if field.name not in ['id', 'tenant_id', 'created_at', 'updated_at', 'created_by', 'updated_by', 'is_deleted', 'deleted_at', 'deleted_by']:
                db_type = get_database_type(field.field_type, field.max_length)
                desired_columns[field.name] = {
                    'type': db_type,
                    'nullable': field.is_nullable,
                    'default': field.default_value,
                    'unique': field.is_unique
                }
        
        # Create table if it doesn't exist
        if not inspector.has_table(table_name):
            create_physical_table(meta_table)
            logging.info(f"Created new table: {table_name}")
            return True
        
        # Find columns to add
        columns_to_add = set(desired_columns.keys()) - set(physical_columns.keys())
        
        # Add missing columns
        for column_name in columns_to_add:
            col_def = desired_columns[column_name]
            
            # Build column definition
            col_sql = f'"{column_name}" {col_def["type"]}'
            
            # Handle nullable and default values according to migration policy
            if not col_def.get('nullable', True) and not col_def.get('default'):
                # Force nullable if no default provided and column is not nullable
                col_sql += ' NULL'
                logging.warning(f"Column {column_name} forced to be nullable due to no default value")
                
                # Update meta field to reflect this change
                meta_field = _Model('MetaField').query.filter_by(table_id=meta_table.id, name=column_name).first()
                if meta_field:
                    meta_field.is_nullable = True
                    db.session.add(meta_field)
            else:
                if not col_def.get('nullable', True):
                    col_sql += ' NOT NULL'
                else:
                    col_sql += ' NULL'
                
                if col_def.get('default'):
                    if col_def['default'] in ['NOW()', 'CURRENT_TIMESTAMP']:
                        col_sql += " DEFAULT CURRENT_TIMESTAMP"
                    else:
                        col_sql += f" DEFAULT '{col_def['default']}'"
            
            if col_def.get('unique'):
                col_sql += ' UNIQUE'
            
            # Execute ADD COLUMN
            alter_sql = f'ALTER TABLE "{table_name}" ADD COLUMN {col_sql}'
            db.session.execute(text(alter_sql))
            logging.info(f"Added column {column_name} to table {table_name}")
        
        # Note: We don't physically delete columns as per migration policy
        # Deleted columns are handled by marking fields as deleted in meta_fields
        
        db.session.commit()
        return True
        
    except Exception as e:
        db.session.rollback()
        logging.error(f"Error migrating table structure for {meta_table.name}: {e}")
        return False

def get_database_type(field_type, max_length=None):
    """Convert meta field type to a portable SQL type string (SQLite/PostgreSQL)."""
    type_mapping = {
        'string': f'VARCHAR({max_length or 255})',
        'integer': 'INTEGER',
        'float': 'REAL',
        'boolean': 'BOOLEAN',
        'date': 'DATE',
        'datetime': 'TIMESTAMP',
        'text': 'TEXT',
        'json': 'JSON',
        'decimal': 'NUMERIC(12,2)',
        'file': 'VARCHAR(500)',
        'image': 'VARCHAR(500)',
        'video': 'VARCHAR(500)',
        'drawing_annotation': 'JSON',
        'foreign_key': 'INTEGER',
        'number': 'INTEGER',
        'email': 'VARCHAR(255)',
        'url': 'VARCHAR(500)',
        'phone': 'VARCHAR(30)',
        'password': 'VARCHAR(255)',
    }
    return type_mapping.get(field_type, 'VARCHAR(255)')

def soft_delete_field(table_id, field_name):
    """Logically delete a field by marking it as deleted"""
    try:
        field = _Model('MetaField').query.filter_by(table_id=table_id, name=field_name).first()
        if field:
            # Add is_deleted column to meta_fields only when missing.
            from sqlalchemy import text, inspect
            inspector = inspect(db.engine)
            if inspector.has_table('meta_fields'):
                columns = {col['name'] for col in inspector.get_columns('meta_fields')}
                if 'is_deleted' not in columns:
                    db.session.execute(text("ALTER TABLE meta_fields ADD COLUMN is_deleted BOOLEAN DEFAULT FALSE"))
                    db.session.commit()
            
            field.is_deleted = True
            db.session.add(field)
            db.session.commit()
            logging.info(f"Logically deleted field {field_name} from table {table_id}")
            return True
    except Exception as e:
        db.session.rollback()
        logging.error(f"Error soft deleting field {field_name}: {e}")
        return False

def create_physical_table(meta_table):
    """Create the actual database table from meta table definition"""
    try:
        # Check if table already exists
        if db.engine.dialect.has_table(db.engine.connect(), meta_table.name):
            logging.info(f"Table {meta_table.name} already exists, running migration instead")
            return migrate_table_structure(meta_table)
        
        # Create table definition
        columns = [Column('id', Integer, primary_key=True),
                   Column('tenant_id', Integer, nullable=False, default=1)]
        
        # Add audit fields if enabled
        if meta_table.audit_enabled:
            columns.extend([
                Column('created_at', TIMESTAMP, default=func.current_timestamp()),
                Column('updated_at', TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp()),
                Column('created_by', Integer, db.ForeignKey('users.id')),
                Column('updated_by', Integer, db.ForeignKey('users.id'))
            ])
        
        # Add soft delete fields if enabled
        if meta_table.soft_delete_enabled:
            columns.extend([
                Column('is_deleted', Boolean, default=False),
                Column('deleted_at', TIMESTAMP),
                Column('deleted_by', Integer, db.ForeignKey('users.id'))
            ])
        
        # Add custom fields (only non-deleted ones)
        for field in meta_table.fields:
            if getattr(field, 'is_deleted', False):
                continue  # Skip logically deleted fields
                
            if field.name in ['id', 'tenant_id', 'created_at', 'updated_at', 'created_by', 'updated_by', 'is_deleted', 'deleted_at', 'deleted_by']:
                continue
            
            column_type = get_sqlalchemy_type(field.field_type, field.max_length)
            column_kwargs = {
                'nullable': field.is_nullable,
                'unique': field.is_unique
            }
            
            if field.default_value:
                column_kwargs['default'] = field.default_value
            
            columns.append(Column(field.name, column_type, **column_kwargs))
        
        # Create table
        table = Table(meta_table.name, db.metadata, *columns, extend_existing=True)
        table.create(db.engine)
        
        logging.info(f"Created physical table: {meta_table.name}")
        return True
        
    except Exception as e:
        logging.error(f"Error creating physical table {meta_table.name}: {e}")
        return False

def get_dynamic_model(table_name):
    """Get or create a dynamic model for the given table name"""
    meta_table = _Model('MetaTable').query.filter_by(name=table_name, is_active=True).first()
    if not meta_table:
        return None
    
    # Ensure physical table is synced with meta table
    migrate_table_structure(meta_table)
    
    return create_dynamic_model(meta_table)

def ensure_meta_tables_exist():
    """Ensure meta tables exist and create default system table definitions"""
    try:
        # Add is_deleted column to meta_fields only when the physical column
        # is actually missing (SQLite has no ADD COLUMN IF NOT EXISTS).
        from sqlalchemy import text, inspect
        inspector = inspect(db.engine)
        if inspector.has_table('meta_fields'):
            columns = {col['name'] for col in inspector.get_columns('meta_fields')}
            if 'is_deleted' not in columns:
                db.session.execute(text("ALTER TABLE meta_fields ADD COLUMN is_deleted BOOLEAN DEFAULT FALSE"))
                db.session.commit()
        
        # Check if patients meta table exists
        patients_meta = _Model('MetaTable').query.filter_by(name='patients').first()
        if not patients_meta:
            # Create patients meta table definition
            patients_meta = _Model('MetaTable')(
                name='patients',
                display_name='Patients',
                module_name='patient_management',
                description='Patient information management',
                is_system_table=True,
                audit_enabled=True,
                soft_delete_enabled=True
            )
            db.session.add(patients_meta)
            db.session.flush()  # Get the ID
            
            # Add patient fields
            patient_fields = [
                {'name': 'patient_number', 'display_name': 'Patient Number', 'field_type': 'string', 'max_length': 50, 'is_nullable': False, 'is_unique': True},
                {'name': 'first_name', 'display_name': 'First Name', 'field_type': 'string', 'max_length': 100, 'is_nullable': False},
                {'name': 'last_name', 'display_name': 'Last Name', 'field_type': 'string', 'max_length': 100, 'is_nullable': False},
                {'name': 'date_of_birth', 'display_name': 'Date of Birth', 'field_type': 'date', 'is_nullable': False},
                {'name': 'gender', 'display_name': 'Gender', 'field_type': 'string', 'max_length': 10},
                {'name': 'phone', 'display_name': 'Phone', 'field_type': 'string', 'max_length': 20},
                {'name': 'email', 'display_name': 'Email', 'field_type': 'string', 'max_length': 100},
                {'name': 'address', 'display_name': 'Address', 'field_type': 'json'},
                {'name': 'emergency_contact', 'display_name': 'Emergency Contact', 'field_type': 'json'},
                {'name': 'insurance_info', 'display_name': 'Insurance Information', 'field_type': 'json'},
                {'name': 'medical_record_number', 'display_name': 'Medical Record Number', 'field_type': 'string', 'max_length': 50, 'is_unique': True},
                {'name': 'registration_date', 'display_name': 'Registration Date', 'field_type': 'datetime'},
                {'name': 'is_active', 'display_name': 'Is Active', 'field_type': 'boolean', 'default_value': 'true'}
            ]
            
            for i, field_data in enumerate(patient_fields):
                field = _Model('MetaField')(
                    table_id=patients_meta.id,
                    display_order=i,
                    **field_data
                )
                db.session.add(field)
        
        # Create appointments meta table
        appointments_meta = _Model('MetaTable').query.filter_by(name='appointments').first()
        if not appointments_meta:
            appointments_meta = _Model('MetaTable')(
                name='appointments',
                display_name='Appointments',
                module_name='clinical_operations',
                description='Patient appointment scheduling',
                is_system_table=True,
                audit_enabled=True,
                soft_delete_enabled=False
            )
            db.session.add(appointments_meta)
            db.session.flush()
            
            appointment_fields = [
                {'name': 'patient_id', 'display_name': 'Patient', 'field_type': 'foreign_key', 'is_nullable': False, 'related_table_id': patients_meta.id, 'display_field': 'first_name,last_name'},
                {'name': 'doctor_id', 'display_name': 'Doctor', 'field_type': 'integer', 'is_nullable': False},
                {'name': 'department_id', 'display_name': 'Department', 'field_type': 'integer'},
                {'name': 'appointment_date', 'display_name': 'Appointment Date', 'field_type': 'datetime', 'is_nullable': False},
                {'name': 'duration_minutes', 'display_name': 'Duration (Minutes)', 'field_type': 'integer', 'default_value': '30'},
                {'name': 'appointment_type', 'display_name': 'Appointment Type', 'field_type': 'string', 'max_length': 50},
                {'name': 'status', 'display_name': 'Status', 'field_type': 'string', 'max_length': 20, 'default_value': 'scheduled'},
                {'name': 'notes', 'display_name': 'Notes', 'field_type': 'text'}
            ]
            
            for i, field_data in enumerate(appointment_fields):
                field = _Model('MetaField')(
                    table_id=appointments_meta.id,
                    display_order=i,
                    **field_data
                )
                db.session.add(field)
        
        db.session.commit()
        
        # Now migrate all system tables to ensure they're synced
        system_tables = _Model('MetaTable').query.filter_by(is_system_table=True).all()
        for table in system_tables:
            migrate_table_structure(table)
        
        logging.info("Meta tables initialized and migrated successfully")
        
    except Exception as e:
        db.session.rollback()
        logging.error(f"Error initializing meta tables: {e}")

def sync_all_tables():
    """Sync all meta tables with their physical counterparts"""
    try:
        all_tables = _Model('MetaTable').query.filter_by(is_active=True).all()
        success_count = 0
        
        for table in all_tables:
            if migrate_table_structure(table):
                success_count += 1
            
        logging.info(f"Successfully synced {success_count} out of {len(all_tables)} tables")
        return success_count, len(all_tables)
        
    except Exception as e:
        logging.error(f"Error syncing tables: {e}")
        return 0, 0

def get_related_tables_for_record(table_name, record_id):
    """Get all tables that have relationships with the given table and record"""
        
    # Find all relationships where this table is either source or target
    relationships = _Model('MetaRelationship').query.filter(
        (_Model('MetaRelationship').source_table_id == _Model('MetaTable').query.filter_by(name=table_name).first().id) |
        (_Model('MetaRelationship').target_table_id == _Model('MetaTable').query.filter_by(name=table_name).first().id)
    ).all()
    
    related_data = {}
    
    for rel in relationships:
        try:
            # Determine if this table is source or target
            if rel.source_table_id == _Model('MetaTable').query.filter_by(name=table_name).first().id:
                # This table is source, get target table records
                target_table = _Model('MetaTable').query.get(rel.target_table_id)
                if target_table and target_table.is_active:
                    target_model = get_dynamic_model(target_table.name)
                    if target_model and hasattr(target_model, rel.target_field):
                        # Query related records
                        related_records = target_model.query.filter(
                            getattr(target_model, rel.target_field) == record_id
                        ).all()
                        
                        if related_records:
                            related_data[target_table.name] = {
                                'table': target_table,
                                'records': related_records,
                                'relationship': rel,
                                'count': len(related_records)
                            }
            else:
                # This table is target, get source table records
                source_table = _Model('MetaTable').query.get(rel.source_table_id)
                if source_table and source_table.is_active:
                    source_model = get_dynamic_model(source_table.name)
                    if source_model and hasattr(source_model, rel.source_field):
                        # Get the value of the foreign key field from current record
                        current_model = get_dynamic_model(table_name)
                        current_record = current_model.query.get(record_id)
                        if current_record and hasattr(current_record, rel.target_field):
                            fk_value = getattr(current_record, rel.target_field)
                            if fk_value:
                                related_record = source_model.query.filter(
                                    getattr(source_model, rel.source_field) == fk_value
                                ).first()
                                
                                if related_record:
                                    related_data[source_table.name] = {
                                        'table': source_table,
                                        'records': [related_record],
                                        'relationship': rel,
                                        'count': 1
                                    }
        except Exception as e:
            logging.error(f"Error processing relationship {rel.name}: {e}")
            continue
    
    return related_data

def get_all_related_records_for_patient(patient_id):
    """Get all records from all tables that reference this patient"""
    related_data = {}
    
    try:
        # Reuse the request-scoped session. Opening an extra session per
        # patient view exhausts the pool under concurrent load.
        from sqlalchemy.orm import joinedload
        session = db.session

        # Eager-load `fields` so template rendering does not trigger lazy loads.
        all_tables = (session.query(_Model('MetaTable'))
                      .options(joinedload(_Model('MetaTable').fields))
                      .filter_by(is_active=True).all())
        
        for table in all_tables:
            if table.name == 'patients':  # Skip the patients table itself
                continue
                
            # Check if this table has a patient_id field by checking meta_fields
            patient_field = None
            try:
                fields = session.query(_Model('MetaField')).filter_by(table_id=table.id, is_deleted=False).all()
                for field in fields:
                    if field.name == 'patient_id':
                        patient_field = field
                        break
            except Exception as e:
                logging.error(f"Error accessing fields for table {table.name}: {e}")
                continue
            
            if patient_field:
                try:
                    # Check if the physical table actually exists and has the required columns
                    from sqlalchemy import text
                    inspector = inspect(db.engine)
                    
                    if not inspector.has_table(table.name):
                        continue
                    
                    columns_info = inspector.get_columns(table.name)
                    column_names = {col['name'] for col in columns_info}
                    
                    if 'patient_id' not in column_names:
                        continue
                    
                    # Use raw SQL to avoid SQLAlchemy model issues
                    query_sql = f'SELECT * FROM "{table.name}" WHERE patient_id = :patient_id'
                    params = {'patient_id': patient_id}
                    if 'tenant_id' in column_names:
                        from hms.services.qf_tenancy import active_tenant_id
                        tenant_id = active_tenant_id()
                        if tenant_id is not None:
                            query_sql += ' AND tenant_id = :tenant_id'
                            params['tenant_id'] = tenant_id
                    
                    # Add soft delete filter if the column exists
                    if table.soft_delete_enabled and 'is_deleted' in column_names:
                        query_sql += " AND (is_deleted = false OR is_deleted IS NULL)"
                    
                    result = session.execute(text(query_sql), params)
                    records = result.fetchall()
                    
                    if records:
                        # Convert to dict format for template
                        record_dicts = []
                        for record in records:
                            record_dict = {}
                            for i, column in enumerate(result.keys()):
                                record_dict[column] = record[i]
                            record_dicts.append(record_dict)
                        
                        related_data[table.name] = {
                            'table': table,
                            'records': record_dicts,
                            'count': len(record_dicts),
                            'display_name': table.display_name
                        }
                        
                except Exception as e:
                    logging.error(f"Error querying table {table.name} for patient {patient_id}: {e}")
                    continue
        
        return related_data
        
    except Exception as e:
        logging.error(f"Error getting related records for patient {patient_id}: {e}")
        return {}

def get_table_data(table_name, filters=None, page=1, per_page=20):
    """Get data from a dynamic table with filtering and pagination"""
    try:
        model = get_dynamic_model(table_name)
        if not model:
            return None, 0
        
        query = model.query
        
        # Apply soft delete filter if applicable and column exists
        meta_table = _Model('MetaTable').query.filter_by(name=table_name).first()
        if meta_table and meta_table.soft_delete_enabled and hasattr(model, 'is_deleted'):
            query = query.filter(model.is_deleted == False)
        
        # Apply filters if provided
        if filters:
            for field, value in filters.items():
                if hasattr(model, field) and value:
                    column = getattr(model, field)
                    if isinstance(value, str):
                        query = query.filter(column.ilike(f'%{value}%'))
                    else:
                        query = query.filter(column == value)
        
        total = query.count()
        records = query.offset((page - 1) * per_page).limit(per_page).all()
        
        return records, total
        
    except Exception as e:
        logging.error(f"Error getting table data for {table_name}: {e}")
        # Rollback the transaction to recover from error
        db.session.rollback()
        return [], 0

def create_table_record(table_name, data):
    """Create a new record in a dynamic table"""
    model = get_dynamic_model(table_name)
    if not model:
        raise ValueError(f"Table {table_name} not found")
    
    # Filter data to only include valid fields (excluding deleted fields)
    meta_table = _Model('MetaTable').query.filter_by(name=table_name).first()
    valid_fields = {field.name for field in meta_table.fields if not getattr(field, 'is_deleted', False)}
    valid_fields.update(['created_by', 'updated_by'])  # Add audit fields
    
    filtered_data = {k: v for k, v in data.items() if k in valid_fields}
    
    record = model(**filtered_data)
    db.session.add(record)
    db.session.commit()
    
    return record

def update_table_record(table_name, record_id, data):
    """Update a record in a dynamic table"""
    model = get_dynamic_model(table_name)
    if not model:
        raise ValueError(f"Table {table_name} not found")
    
    record = model.query.get(record_id)
    if not record:
        raise ValueError(f"Record {record_id} not found")
    
    # Filter data to only include valid fields (excluding deleted fields)
    meta_table = _Model('MetaTable').query.filter_by(name=table_name).first()
    valid_fields = {field.name for field in meta_table.fields if not getattr(field, 'is_deleted', False)}
    valid_fields.add('updated_by')  # Add audit field
    
    for key, value in data.items():
        if key in valid_fields and hasattr(record, key):
            setattr(record, key, value)
    
    if hasattr(record, 'updated_at'):
        setattr(record, 'updated_at', func.current_timestamp())
    
    db.session.commit()
    return record

def soft_delete_record(table_name, record_id, user_id):
    """Soft delete a record in a dynamic table"""
    model = get_dynamic_model(table_name)
    if not model:
        raise ValueError(f"Table {table_name} not found")
    
    record = model.query.get(record_id)
    if not record:
        raise ValueError(f"Record {record_id} not found")
    
    meta_table = _Model('MetaTable').query.filter_by(name=table_name).first()
    if meta_table.soft_delete_enabled and hasattr(record, 'is_deleted'):
        record.is_deleted = True
        record.deleted_at = func.current_timestamp()
        record.deleted_by = user_id
        db.session.commit()
        return True
    else:
        # Hard delete if soft delete not enabled
        db.session.delete(record)
        db.session.commit()
        return True
