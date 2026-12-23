#!/bin/sh
set -e

# Only the API container migrates and seeds; the worker, beat and simulators set MIGRATE=false.
if [ "${MIGRATE:-true}" = "true" ]; then
  python manage.py migrate --noinput
  python manage.py createcachetable
  if [ "${SEED_DEMO:-false}" = "true" ]; then
    python manage.py seed_demo
  fi
fi

exec "$@"
