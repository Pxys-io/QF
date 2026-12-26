import io, sys, base64
import os
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import FileUpload, FormSubmission
app.config['WTF_CSRF_ENABLED']=False
c=app.test_client()
c.post('/auth/login', data={'username':'admin','password':'admin123'}, follow_redirects=True)
# minimal 1x1 png
png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')
r=c.post('/q/api/upload', data={'file': (io.BytesIO(png), 'dot.png')}, content_type='multipart/form-data')
print('upload', r.status_code, r.get_json())
j=r.get_json(); fid=j['file_id']
with app.app_context():
    fu=db.session.get(FileUpload, fid)
    stored = fu.stored_filename
    stored_path = fu.file_path
r2=c.get(f"/q/files/{fid}/{stored}")
print('serve', r2.status_code, r2.headers.get('Content-Type'), len(r2.data))
print('stored path', stored_path, 'exists?', os.path.exists(os.path.join(app.config['UPLOAD_FOLDER'], stored_path)))
assert r2.status_code == 200
