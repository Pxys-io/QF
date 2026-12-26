"""Type-aware dynamic fields: image/file storage, JSON sub-fields, annotations."""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'test.db'))
from app import app
from hms.models import MetaTable, MetaField

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)

# Create a dynamic table
c.post('/q/core.tables/action/core.table.save', data={
    'name': 'field_demo', 'display_name': 'Field Demo', 'module_name': 'custom',
    'is_active': 'y', 'audit_enabled': 'y', 'soft_delete_enabled': 'n',
}, follow_redirects=True)
with app.app_context():
    mt = MetaTable.query.filter_by(name='field_demo').first()
    assert mt, 'table not created'
    mtid = mt.id

# Image field with storage config
r = c.post(f'/q/core.tables/action/core.field.save', data={
    'table_id': mtid, 'name': 'photo', 'display_name': 'Photo', 'field_type': 'image',
    'storage_folder': 'patient_photos', 'naming_convention': 'prefix_timestamp_uuid',
    'filename_prefix': 'patient', 'allowed_extensions': 'png,jpg', 'max_file_size': '2',
    'display_order': '0', 'is_nullable': 'y', 'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
}, follow_redirects=True)
assert r.status_code == 200

# JSON field with sub-fields
schema = json.dumps([
    {'name': 'age', 'label': 'Age', 'type': 'number', 'required': False},
    {'name': 'note', 'label': 'Note', 'type': 'text', 'required': False},
    {'name': 'clip', 'label': 'Clip', 'type': 'video', 'required': False},
    {'name': 'tags', 'label': 'Tags', 'type': 'list_values', 'options': ['a', 'b'], 'required': False},
])
c.post(f'/q/core.tables/action/core.field.save', data={
    'table_id': mtid, 'name': 'extra', 'display_name': 'Extra', 'field_type': 'json',
    'json_fields': schema, 'display_order': '1', 'is_nullable': 'y',
    'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
}, follow_redirects=True)

# Annotation field with base image config
c.post(f'/q/core.tables/action/core.field.save', data={
    'table_id': mtid, 'name': 'sketch', 'display_name': 'Sketch', 'field_type': 'drawing_annotation',
    'base_image_url': '/uploads/image/base.png', 'canvas_width': '640', 'canvas_height': '480',
    'drawing_tools': 'pen,circle', 'display_order': '2', 'is_nullable': 'y',
    'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
}, follow_redirects=True)

with app.app_context():
    photo = MetaField.query.filter_by(table_id=mtid, name='photo').first()
    extra = MetaField.query.filter_by(table_id=mtid, name='extra').first()
    sketch = MetaField.query.filter_by(table_id=mtid, name='sketch').first()
    assert photo.field_config['storage_folder'] == 'patient_photos', photo.field_config
    assert photo.field_config['naming_convention'] == 'prefix_timestamp_uuid'
    assert photo.field_config['allowed_extensions'] == ['png', 'jpg']
    assert photo.field_config['max_file_size'] == 2
    assert extra.field_config['schema'][0]['name'] == 'age', extra.field_config
    assert sketch.field_config['canvas_width'] == 640
    assert sketch.field_config['base_image_url'] == '/uploads/image/base.png'
print('OK field configs persisted')

# Submit a dynamic record with real files + JSON + annotation
png = open('/tmp/hms_dot.png', 'wb')
import base64
png.write(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='))
png.close()

payload = {
    'table': 'field_demo',
    'photo': (open('/tmp/hms_dot.png', 'rb'), 'photo.png'),
    'extra': json.dumps({'age': 42, 'note': 'hello'}),
    'sketch': json.dumps({'paths': [{'type': 'path', 'points': [{'x': 1, 'y': 2}], 'color': '#f00', 'width': 3}],
                          'canvas_width': 640, 'canvas_height': 480}),
}
r = c.post('/q/core.data/action/core.record.create', data=payload,
           content_type='multipart/form-data', follow_redirects=True)
assert r.status_code == 200, r.status_code
body = r.get_data(as_text=True)
assert 'Error creating record' not in body, body[:800]

with app.app_context():
    from packs.core_platform.services.dynamic import get_dynamic_model
    model = get_dynamic_model('field_demo')
    rec = model.query.first()
    assert rec, 'record not created'
    assert rec.photo.startswith('patient_photos/patient_'), rec.photo
    assert rec.photo.endswith('.png')
    assert rec.extra == {'age': 42, 'note': 'hello'}, rec.extra
    assert rec.sketch['canvas_width'] == 640, rec.sketch
    stored = os.path.join(app.config['UPLOAD_FOLDER'], rec.photo)
    assert os.path.exists(stored), stored
    rec_id = rec.id
    old_photo = rec.photo
print('OK record with image/JSON/annotation saved')

# Edit without re-uploading the image must preserve the existing path.
r = c.post('/q/core.data/action/core.record.update', data={
    'table': 'field_demo', 'record_id': rec_id,
    'extra': json.dumps({'age': 43, 'note': 'updated'}),
    'sketch': '',  # no new drawing
}, content_type='multipart/form-data', follow_redirects=True)
assert r.status_code == 200
with app.app_context():
    from packs.core_platform.services.dynamic import get_dynamic_model
    model = get_dynamic_model('field_demo')
    rec = model.query.first()
    assert rec.photo == old_photo, (rec.photo, old_photo)
    assert rec.extra['age'] == 43
print('OK edit preserves uploads')

# The configuration UI is rendered for the relevant types.
r = c.get(f'/q/core.tables/field-new?table_id={mtid}')
html = r.get_data(as_text=True)
assert 'Storage folder' in html and 'Naming' in html
assert 'JSON schema' in html and 'Annotation options' in html
print('OK field editor sections render')

print('DYNAMIC FIELD TYPES PASSED')
