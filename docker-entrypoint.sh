#!/bin/sh
set -e
# Create/upgrade the SQLite schema and seed baseline data, then start the app.
python manage.py init-db
exec "$@"
