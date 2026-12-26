#!/bin/sh
set -e

# Apply database migrations before serving. The app can run on SQLite locally
# or PostgreSQL in production; DATABASE_URL decides.
#
# SINGLE WORKER ONLY: analysis idempotency locks, brief-save serialisation and
# rate limiters are process-local (not shared across processes). All supported
# launch configs pin --workers 1; multi-worker / multi-instance scaling is not
# supported. See docs/SECURITY_AND_RETENTION.md.
alembic upgrade head

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
