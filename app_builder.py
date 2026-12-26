"""WSGI entrypoint for the standalone QF visual builder."""
import os

from qf_builder_app import create_builder_app

app = create_builder_app()

if __name__ == '__main__':
    app.run(host=os.environ.get('BUILDER_HOST', '127.0.0.1'),
            port=int(os.environ.get('BUILDER_PORT', '5001')),
            debug=os.environ.get('FLASK_DEBUG', '0').lower()
            in ('1', 'true', 'on', 'yes'))
