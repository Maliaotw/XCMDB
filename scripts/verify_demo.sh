#!/usr/bin/env bash
# Prove the public demo image works on what a free host gives it: one container, 0.1 CPU, 512 MB.
#
#   scripts/verify_demo.sh            # build → start Postgres + Redis → cold start → story → cleanup
#   E2E_BASE_URL=https://… scripts/verify_demo.sh story   # only the click-through, against a live URL
#
# Evidence (timings, memory, screenshots) lands in verify-evidence/<RUN_ID>/ like scripts/verify.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_ID="${RUN_ID:-demo-$(date +%Y%m%d-%H%M%S)}"
EVIDENCE="$ROOT/verify-evidence/$RUN_ID"
NAME="${DEMO_NAME:-xcmdb-demo-verify}"
PORT="${DEMO_PORT:-18090}"
PG_PORT="${DEMO_PG_PORT:-15434}"
CPUS="${DEMO_CPUS:-0.1}"
MEMORY="${DEMO_MEMORY:-512m}"
IMAGE="${DEMO_IMAGE:-xcmdb-demo:verify}"
mkdir -p "$EVIDENCE"

cleanup() { docker rm -f "$NAME" "$NAME-db" "$NAME-redis" >/dev/null 2>&1 || true; }

story() {
  local base="${E2E_BASE_URL:-http://localhost:$PORT}"
  echo "→ the demo story against $base (screenshots in $EVIDENCE)"
  if [[ "${PW_DOCKER:-}" == 1 ]]; then
    docker run --rm --network host -u 0 -v "$ROOT/frontend:/app" -v "$EVIDENCE:/evidence" -w /app \
      -e PW_CHROMIUM_PATH=/usr/bin/chromium-browser -e E2E_BASE_URL="$base" -e EVIDENCE_DIR=/evidence \
      --entrypoint sh zenika/alpine-chrome:with-node -c "node node_modules/@playwright/test/cli.js test --config playwright.demo.config.ts" \
      | tee "$EVIDENCE/story.log"
  else
    (cd "$ROOT/frontend" && E2E_BASE_URL="$base" EVIDENCE_DIR="$EVIDENCE" pnpm exec playwright test --config playwright.demo.config.ts) \
      | tee "$EVIDENCE/story.log"
  fi
}

wait_for() {  # wait_for <url> <grep pattern> <timeout s>; prints the seconds it took
  local start=$SECONDS
  until curl -sf "$1" 2>/dev/null | grep -q "$2"; do
    (( SECONDS - start > $3 )) && { echo "timeout waiting for $1" >&2; docker logs --tail 50 "$NAME" >&2; return 1; }
    sleep 0.5
  done
  echo $(( SECONDS - start ))
}

launch() {
  [[ "${VERIFY_NO_BUILD:-}" == 1 ]] || docker build -t "$IMAGE" -f "$ROOT/deploy/demo/Dockerfile" "$ROOT"
  cleanup
  docker run -d --name "$NAME-db" -p "127.0.0.1:$PG_PORT:5432" -e POSTGRES_USER=xcmdb -e POSTGRES_PASSWORD=xcmdb \
    -e POSTGRES_DB=xcmdb postgres:17-alpine >/dev/null
  docker run -d --name "$NAME-redis" -p "127.0.0.1:$((PG_PORT + 1)):6379" redis:7-alpine >/dev/null
  until docker exec "$NAME-db" pg_isready -U xcmdb >/dev/null 2>&1; do sleep 1; done
  # Throwaway values: nothing here is a real secret.
  docker run -d --name "$NAME" --network host --cpus "$CPUS" --memory "$MEMORY" \
    -e PORT="$PORT" -e DJANGO_SECRET_KEY=verify-demo-only-not-a-secret-0123456789 \
    -e AGENT_MASTER_KEY=verify-demo-only-agent-master-key-0123456789 \
    -e DATABASE_URL="postgres://xcmdb:xcmdb@127.0.0.1:$PG_PORT/xcmdb" -e CELERY_BROKER_URL="redis://127.0.0.1:$((PG_PORT + 1))/0" \
    -e DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1 -e DJANGO_CSRF_TRUSTED_ORIGINS="http://localhost:$PORT" \
    -e REFRESH_COOKIE_SECURE=false -e SESSION_COOKIE_SECURE=false -e CSRF_COOKIE_SECURE=false -e LOG_FORMAT=json \
    -e THROTTLE_LOGIN=30/min \
    "$IMAGE" >/dev/null
  local up reset
  up=$(wait_for "http://localhost:$PORT/api/healthz" ok 300)
  reset=$(wait_for "http://localhost:$PORT/api/readyz" '"last_reset_at": "2' 600)
  echo "first start (empty database: migrate + seed + baseline) on $CPUS CPU: answers after ${up}s, demo data ready after $((up + reset))s" \
    | tee "$EVIDENCE/timings.txt"
  # A wake-up is a restart with the data already there: that is what a visitor waits for.
  docker restart "$NAME" >/dev/null
  up=$(wait_for "http://localhost:$PORT/api/healthz" ok 300)
  echo "restart (data present, no reset): answers after ${up}s" | tee -a "$EVIDENCE/timings.txt"
  curl -s -o /dev/null -w "index.html: %{http_code} in %{time_total}s\n" "http://localhost:$PORT/" | tee -a "$EVIDENCE/timings.txt"
  sleep 20  # let the worker boot and send one round of agent reports
}

stats() {
  docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}' "$NAME" | tee "$EVIDENCE/memory.txt"
  local errors
  errors=$(docker logs "$NAME" 2>&1 | grep -c '"level": "ERROR"' || true)  # grep -c exits 1 on zero matches
  echo "error log lines: $errors" | tee -a "$EVIDENCE/memory.txt"
}

case "${1:-all}" in
  launch) launch ;;
  story) story ;;
  cleanup) cleanup ;;
  all)
    trap cleanup EXIT
    launch
    story
    stats
    ;;
  *) echo "usage: $0 [all|launch|story|cleanup]" >&2; exit 2 ;;
esac
