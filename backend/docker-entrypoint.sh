#!/bin/sh
# Apply DB migrations when a database is configured, then start the API.
# A failed migration must not block startup: the backend runs in-memory and /api/health shows it.
if [ -n "$POSTGRES_PASSWORD" ]; then
  alembic upgrade head || echo '{"event": "migration_failed", "level": "warning"}'
fi
exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --proxy-headers
