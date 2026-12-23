#!/bin/sh
# The public demo's one container: migrate, serve, then start the worker. If either process
# exits, the container exits and the host restarts it (the worker reaps what was left on the way up).
set -eu

web=""
worker=""
stop() {
  # shellcheck disable=SC2086  # empty pids are dropped on purpose
  kill -TERM $web $worker 2>/dev/null || true
  wait
  exit 143
}
trap stop TERM INT  # from the first line: a `docker stop` during start-up must not wait for SIGKILL

# One Python start-up for both (each start-up costs seconds on a fraction of a CPU).
python -c 'import django; django.setup(); from django.core.management import call_command as c; c("migrate", interactive=False); c("createcachetable")'

export DEMO_AGENT_SERVER="${DEMO_AGENT_SERVER:-http://127.0.0.1:${PORT}}"

gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}" \
  --workers "${WEB_WORKERS:-1}" --threads "${WEB_THREADS:-4}" --timeout 60 \
  --access-logfile - &
web=$!

# The site answers before the worker starts: on a fraction of a CPU, the visitor comes first.
# Ready = *our* gunicorn says 200; if it dies (port taken, import error) stop at once.
WEB_PID=$web python - <<'PY' || exit 1
import os, time, urllib.error, urllib.request

url, pid = "http://127.0.0.1:%s/api/healthz" % os.environ["PORT"], int(os.environ["WEB_PID"])
for _ in range(480):
    try:
        os.kill(pid, 0)
    except OSError:
        raise SystemExit("gunicorn exited during start-up")
    try:
        if urllib.request.urlopen(url, timeout=2).status == 200:
            break
    except (urllib.error.URLError, OSError):
        pass
    time.sleep(0.5)
else:
    raise SystemExit("gunicorn did not come up")
PY

nice -n 10 celery -A config worker --pool solo --beat --schedule /tmp/celerybeat-schedule \
  --loglevel "${CELERY_LOG_LEVEL:-INFO}" &
worker=$!

# Whichever stops first takes the container down with it.
while kill -0 "$web" 2>/dev/null && kill -0 "$worker" 2>/dev/null; do sleep 2; done
kill -TERM "$web" "$worker" 2>/dev/null || true
wait
exit 1
