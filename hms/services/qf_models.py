"""Model registry for core and connector-pack ORM classes.

The core owns generic models. A pack registers its model module here; the
classes remain in the shared SQLAlchemy metadata and are exposed on
``hms.models`` so existing QF model-name resolution keeps working.
"""
from __future__ import annotations

MODELS: dict[str, type] = {}


def register_models(module) -> list[str]:
    registered = []
    import hms.models as core_models
    for name in dir(module):
        obj = getattr(module, name)
        if isinstance(obj, type) and hasattr(obj, '__tablename__'):
            MODELS[name] = obj
            setattr(core_models, name, obj)
            registered.append(name)
    return registered


def get_model(name: str):
    if name in MODELS:
        return MODELS[name]
    import hms.models as core_models
    # Use __dict__ so the module-level lazy resolver is not re-entered.
    return core_models.__dict__.get(name)


def _class_name(table_name: str) -> str:
    return ''.join(part.capitalize() for part in table_name.split('_'))


def ensure_tenant_columns(schema=None) -> list[str]:
    """Ensure tenant_id is mapped on ORM models for tenant-owned tables.

    The YAML schema is the source of truth. Explicit Python pack models may not
    declare tenant_id yet; we add the mapped column dynamically so runtime
    scoping works consistently.
    """
    from hms.extensions import db
    from hms.services.qf_schema import load_schema
    import hms.models as core_models

    schema = schema or load_schema()
    changed = []
    by_table = {}
    for cls in list(MODELS.values()) + list(core_models.__dict__.values()):
        table = getattr(cls, '__tablename__', None)
        if table and isinstance(cls, type) and hasattr(cls, '__mapper__'):
            by_table.setdefault(table, cls)
    for table_name, spec in schema.items():
        if table_name == 'tenants':
            continue
        columns = spec.columns if hasattr(spec, 'columns') else (spec.get('columns') or {})
        if 'tenant_id' not in columns:
            continue
        cls = by_table.get(table_name)
        if cls is None or hasattr(cls, 'tenant_id'):
            continue
        try:
            col = db.Column('tenant_id', db.Integer, index=True, nullable=True)
            cls.__table__.append_column(col)
            cls.__mapper__.add_property('tenant_id', cls.__table__.c.tenant_id)
            changed.append(table_name)
        except Exception:
            # Best effort; schema/DB still has the column.
            continue
    return changed


def load_schema_models(manifest=None) -> list[str]:
    """Generate declarative models for schema tables without an explicit class.

    This is the QF-only path for a new vertical/project: declare tables in
    ``qf/db/tables``, and the engine maps them. Existing core/pack models win,
    so the healthcare build is unchanged.
    """
    from hms.extensions import db
    from hms.services.qf_schema import load_schema, parse_type
    import hms.models as core_models

    schema = load_schema(manifest)
    mapped = {getattr(model, '__tablename__', None)
              for model in list(MODELS.values()) +
              list(core_models.__dict__.values())
              if hasattr(model, '__tablename__')}
    mapped |= set(db.metadata.tables)
    generated = []
    for table_name, spec in schema.items():
        if table_name in mapped:
            continue
        table_args = []
        for index in spec.indexes:
            table_args.append(db.Index(index.name, *index.columns,
                                       unique=index.unique))
        for unique in spec.unique_constraints:
            table_args.append(db.UniqueConstraint(*unique.columns,
                                                  name=unique.name))
        attrs = {'__tablename__': table_name}
        if table_args:
            attrs['__table_args__'] = tuple(table_args)
        for column_name, column in spec.columns.items():
            kwargs = {}
            if column.primary_key:
                kwargs['primary_key'] = True
            if not column.nullable:
                kwargs['nullable'] = False
            if column.unique:
                kwargs['unique'] = True
            if column.autoincrement and column.primary_key:
                kwargs['autoincrement'] = True
            if getattr(column, 'has_default', False) and column.default is not None:
                default = column.default
                if (isinstance(default, str)
                        and default.strip().lower() in ('current_timestamp', 'now()')):
                    kwargs['server_default'] = db.text('CURRENT_TIMESTAMP')
                else:
                    kwargs['default'] = default
            if getattr(column, 'has_server_default', False) and column.server_default is not None:
                kwargs['server_default'] = db.text(str(column.server_default))
            attrs[column.name if hasattr(column, 'name') else column_name] = db.Column(
                parse_type(column.type), **kwargs)
        cls = type(_class_name(table_name), (db.Model,), attrs)
        MODELS[cls.__name__] = cls
        setattr(core_models, cls.__name__, cls)
        # Also register common singular alias (tenants -> Tenant).
        singular = cls.__name__
        if singular.endswith('ies'):
            singular = singular[:-3] + 'y'
        elif singular.endswith('ses'):
            singular = singular[:-2]
        elif singular.endswith('s') and not singular.endswith('ss'):
            singular = singular[:-1]
        if singular != cls.__name__ and singular not in MODELS:
            MODELS[singular] = cls
            setattr(core_models, singular, cls)
        generated.append(cls.__name__)
    _apply_generated_relations()
    ensure_tenant_columns(schema)
    return generated


def _apply_generated_relations() -> None:
    """Materialise ``name``-declared relations on generated models.

    Explicit pack models own their relationships and are never touched. For a
    schema-only vertical this is what lets a page read ``record.patient`` or
    ``record.team`` from a table that has no Python class.
    """
    from sqlalchemy.orm import relationship

    from hms.extensions import db
    from hms.services.qf_db import load_relations

    try:
        relations = load_relations()
    except Exception:
        return
    import hms.models as core_models
    by_table = {}
    for cls in list(MODELS.values()) + list(core_models.__dict__.values()):
        table = getattr(cls, '__tablename__', None)
        if table and table not in by_table:
            by_table[table] = cls
    for key, spec in relations.items():
        attr = spec.get('name')
        if not attr:
            continue
        source = by_table.get(spec.get('from', ''))
        target = by_table.get(spec.get('to', ''))
        if source is None or target is None:
            continue
        if hasattr(source, attr):
            continue
        kind = spec.get('type')
        foreign_key = spec.get('foreign_key')
        try:
            if kind == 'belongs_to':
                column = getattr(source, foreign_key, None)
                if column is None:
                    continue
                prop = relationship(
                    target, foreign_keys=[column],
                    primaryjoin=lambda t=target, c=column: t.id == c,
                    backref=spec.get('backref'))
            elif kind == 'has_many':
                column = getattr(target, foreign_key, None)
                if column is None:
                    continue
                prop = relationship(
                    target, foreign_keys=[column],
                    primaryjoin=lambda s=source, c=column: s.id == c,
                    backref=spec.get('backref'))
            else:
                continue
            db.inspect(source).add_property(attr, prop)
        except Exception:
            # A relation that cannot be mapped must not stop the app from
            # starting; the table and its columns remain usable.
            continue
