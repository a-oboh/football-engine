#!/usr/bin/env bash
set -euo pipefail

if [ "${RUN_MIGRATIONS_ON_START:-false}" = "true" ]; then
  echo "[entrypoint] Running database migrations..."
  alembic upgrade head
fi

if [ "${BOOTSTRAP_DATA_ON_START:-false}" = "true" ]; then
  echo "[entrypoint] Checking historical CSV bootstrap (--only-if-empty)..."
  football-analytics bootstrap-data --only-if-empty
fi

echo "[entrypoint] Starting Football Engine Lab API on 0.0.0.0:${PORT:-8000} (workers=${WEB_CONCURRENCY:-1})..."
exec football-analytics serve \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" \
  --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"
