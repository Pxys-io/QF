"""Qrokflow widget, upload/download and custom builder regressions."""
import base64
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import FileUpload, QrokflowWidget

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

# --- Built-in catalogue -----------------------------------------------------
response = client.get('/q/system.admin/widgets')
assert response.status_code == 200
page = response.get_data(as_text=True)
assert 'File upload' in page and 'Image annotation' in page and 'External viewer' in page
print('OK built-in widget catalogue renders in the system page')

# --- Custom widget builder --------------------------------------------------
with app.app_context():
    existing = QrokflowWidget.query.filter_by(key='test.patient_banner').first()
    if existing:
        db.session.delete(existing)
        db.session.commit()

response = client.post('/q/system.admin/action/system.widget.save', data={
    'key': 'test.patient_banner',
    'name': 'Patient banner',
    'category': 'record',
    'description': 'Test custom widget',
    'status': 'published',
    'html_template': '<div class="banner"><strong>{{ data.patient.name }}</strong>'
                     '<div>{{ data.value }}</div></div>',
    'css': '.banner { border: 1px solid #ccc; padding: 1rem; }',
    'js': 'console.log(window.QROKFLOW_DATA);',
    'height': '180',
    'preview_data': '{"name": "Sample Patient"}',
    'assets': '',
}, follow_redirects=False)
assert response.status_code in (302, 303), response.status_code
with app.app_context():
    widget = QrokflowWidget.query.filter_by(key='test.patient_banner').first()
    assert widget and widget.status == 'published'
    widget_id = widget.id
assert client.get(f'/q/system.admin/widget-preview?widget_id={widget_id}').status_code == 200
preview = client.get(f'/q/system.admin/widget-preview?widget_id={widget_id}').get_data(as_text=True)
assert 'qrokflow-custom-widget' in preview
assert 'Sample Patient' in preview
print('OK custom widget builder creates and previews a sandboxed widget')

# --- Generic upload/download ------------------------------------------------
png = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')
response = client.post('/q/api/upload',
                       data={'file': (io.BytesIO(png), 'scan.png')},
                       content_type='multipart/form-data')
assert response.status_code == 200
payload = response.get_json()
with app.app_context():
    upload = db.session.get(FileUpload, payload['file_id'])
    assert upload is not None
    stored = upload.stored_filename
response = client.get(f"/q/files/{payload['file_id']}/{stored}")
assert response.status_code == 200
assert response.data.startswith(b'\x89PNG')
print('OK generic Qrokflow upload and download work')

print('QROKFLOW WIDGET TESTS PASSED')
