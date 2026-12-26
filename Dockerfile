FROM python:3.12-slim

WORKDIR /app

# curl is used by the container health check; no libpq needed for SQLite.
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x /app/docker-entrypoint.sh

RUN mkdir -p instance uploads/{image,video,document,audio,presentation,spreadsheet,archive,other,temp}

ENV FLASK_APP=app.py \
    FLASK_ENV=production \
    PYTHONPATH=/app \
    BIND=0.0.0.0:5000

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:5000/health || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "--config", "gunicorn.conf.py", "app:app"]
