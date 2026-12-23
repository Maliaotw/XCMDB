#!/bin/sh
set -e

python manage.py migrate --noinput
python manage.py createcachetable

if [ "${SEED_DEMO:-false}" = "true" ]; then
  python manage.py seed_demo
fi

exec "$@"
