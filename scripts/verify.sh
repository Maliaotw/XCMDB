#!/usr/bin/env bash
# Prove XCMDB works the way a user sees it: launch an isolated stack, check it, drive it, keep evidence.
#
#   scripts/verify.sh all        # launch → doctor → drive → cleanup (evidence is kept)
#   scripts/verify.sh launch|doctor|drive|cleanup
#
# Env: RUN_ID, WEB_PORT (18080), DB_PORT (15433), VERIFY_NO_BUILD=1 (reuse images),
#      PW_DOCKER=1 (run Playwright in a container with Chromium instead of a local browser)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_ID="${RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
export WEB_PORT="${WEB_PORT:-18080}" DB_PORT="${DB_PORT:-15433}"
PROJECT="xcmdb-verify"
BASE="http://localhost:${WEB_PORT}"
EVIDENCE="${EVIDENCE_DIR:-$ROOT/verify-evidence/$RUN_ID}"
compose() { docker compose -f "$ROOT/compose.yaml" -p "$PROJECT" "$@"; }

launch() {
  local build=(--build)
  [[ "${VERIFY_NO_BUILD:-}" == 1 ]] && build=(--no-build)
  echo "→ launching isolated stack '$PROJECT' on $BASE (fresh database)"
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  compose up -d "${build[@]}" --wait
}

# Read the whole body first: `curl | grep -q` fails under pipefail when grep stops early (SIGPIPE).
has() { grep -qF -- "$2" <<<"$1"; }

doctor() {
  echo "→ doctor"
  has "$(curl -fsS "$BASE/api/healthz")" '"ok"' || { echo "FAIL healthz"; return 1; }
  has "$(curl -fsS "$BASE/")" '<title>XCMDB</title>' || { echo "FAIL SPA not served"; return 1; }
  has "$(curl -fsS "$BASE/api/schema")" '2.0.0-phase1' || { echo "FAIL wrong API version"; return 1; }
  has "$(compose logs backend)" '資源合計 592' || { echo "FAIL seed did not run on a fresh database"; return 1; }
  echo "  ok: API healthy, SPA served, schema 2.0.0-phase1, seed 592 resources"
}

drive() {
  mkdir -p "$EVIDENCE"
  echo "→ API journeys (evidence: $EVIDENCE/api.jsonl)"
  python3 "$ROOT/scripts/verify_api.py" --base "$BASE" --evidence "$EVIDENCE" | tee "$EVIDENCE/api.log"
  echo "→ browser journeys (Playwright, screenshots in $EVIDENCE)"
  if [[ "${PW_DOCKER:-}" == 1 ]]; then
    docker run --rm --network host -u 0 -v "$ROOT/frontend:/app" -v "$EVIDENCE:/evidence" -w /app \
      -e PW_CHROMIUM_PATH=/usr/bin/chromium-browser -e E2E_BASE_URL="$BASE" -e EVIDENCE_DIR=/evidence \
      --entrypoint sh zenika/alpine-chrome:with-node -c "node node_modules/@playwright/test/cli.js test" \
      | tee "$EVIDENCE/e2e.log"
  else
    (cd "$ROOT/frontend" && E2E_BASE_URL="$BASE" EVIDENCE_DIR="$EVIDENCE" pnpm exec playwright test) | tee "$EVIDENCE/e2e.log"
  fi
  compose exec -T db psql -U xcmdb -At -c \
    "select kind, count(*) from inventory_resource group by kind order by kind" > "$EVIDENCE/db-readback.txt"
  echo "  db readback: $(tr '\n' ' ' < "$EVIDENCE/db-readback.txt")"
}

cleanup() {
  echo "→ cleanup (stack and its volume only; evidence stays in $EVIDENCE)"
  compose down -v --remove-orphans >/dev/null
}

case "${1:-all}" in
  launch) launch ;;
  doctor) doctor ;;
  drive) drive ;;
  cleanup) cleanup ;;
  all)
    trap cleanup EXIT
    # Separate statements so `set -e` stops at the first failing step (an && chain would not).
    launch
    doctor
    drive
    echo "✓ verified; evidence in $EVIDENCE"
    ;;
  *) echo "usage: $0 [all|launch|doctor|drive|cleanup]" >&2; exit 2 ;;
esac
