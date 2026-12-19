#!/usr/bin/env bash
# Start command for the hosted web service.
set -euo pipefail

python manage.py migrate --noinput

# The free plan has no shell, so demo data is (re)seeded on start. seed_demo is
# idempotent and tops up shows for the coming days.
if [ "${SEED_ON_START:-false}" = "true" ]; then
  python manage.py seed_demo
fi

# Optional booking history for the dashboard; does nothing once it exists.
if [ -n "${SEED_BOOKINGS_COUNT:-}" ]; then
  python manage.py seed_bookings --count "$SEED_BOOKINGS_COUNT"
fi

# Render's free plan has no background workers, so a small Celery worker with the
# beat scheduler runs next to gunicorn. On a paid plan, set RUN_CELERY_IN_WEB=false
# and run `celery -A bookmyseat worker --beat` as its own service instead.
if [ "${RUN_CELERY_IN_WEB:-true}" = "true" ]; then
  celery -A bookmyseat worker --beat --concurrency 1 --loglevel INFO &
fi

exec gunicorn bookmyseat.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-2}" \
  --timeout 60 \
  --access-logfile -
