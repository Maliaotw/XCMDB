#!/usr/bin/env bash
# Prove XCMDB works the way a user sees it: launch an isolated stack, check it, drive it, keep evidence.
#
#   scripts/verify.sh all        # launch → doctor → drive → cleanup (evidence is kept)
#   scripts/verify.sh launch|doctor|drive|cleanup
#
# Env: RUN_ID, WEB_PORT (18080), DB_PORT (15433), VERIFY_NO_BUILD=1 (reuse images),
#      (the verify stack reaps dead workers fast and allows a test-only delay; see the exports below)
#      PW_DOCKER=1 (run Playwright in a container with Chromium instead of a local browser)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_ID="${RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
export WEB_PORT="${WEB_PORT:-18080}" DB_PORT="${DB_PORT:-15433}"
# Phase 2 journeys kill a worker mid-run and need the reaper to notice within seconds, not minutes.
export COLLECT_STALE_SECONDS=15 COLLECT_REAP_INTERVAL=5 COLLECT_ALLOW_DEBUG_DELAY=true COLLECT_RETRY_BACKOFF=1,1
# The journeys log in dozens of times a minute from one address; the real limits are unit-tested.
export THROTTLE_LOGIN=1000/min THROTTLE_ANON=1000/min THROTTLE_USER=5000/min
# Phase 5: the fake hosts' agents report every 5 s and go 失聯 after 20 s, so stopping one shows up
# within a minute instead of five (the 5-minute default is unit-tested).
export AGENT_INTERVAL=5 AGENT_SIM_INTERVAL=10 AGENT_LOST_SECONDS=20 AGENT_SWEEP_SECONDS=5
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
  has "$(curl -fsS "$BASE/api/schema")" '2.0.0-phase5' || { echo "FAIL wrong API version"; return 1; }
  has "$(compose logs backend)" '資源合計 598' || { echo "FAIL seed did not run on a fresh database"; return 1; }
  has "$(compose logs backend)" '採集來源 4' || { echo "FAIL collect sources were not seeded"; return 1; }
  has "$(compose logs sim-setup)" 'vcsim：VM' || { echo "FAIL simulators were not seeded"; return 1; }
  has "$(compose ps --status running --services)" 'worker' || { echo "FAIL celery worker not running"; return 1; }
  has "$(compose logs backend)" '可下發主機 5' || { echo "FAIL config hosts were not seeded"; return 1; }
  has "$(compose ps --status running --services)" 'fakehost-5' || { echo "FAIL fake hosts not running"; return 1; }
  has "$(compose logs backend)" 'Agent 40（失聯 2）' || { echo "FAIL agents were not seeded"; return 1; }
  has "$(compose ps --status running --services)" 'agent-sim' || { echo "FAIL agent-sim not running"; return 1; }
  echo "  ok: API healthy, SPA served, schema 2.0.0-phase5, seed 598 resources + 4 sources, simulators seeded, worker up, 5 fake hosts, 40 agents"
}

drive() {
  mkdir -p "$EVIDENCE"
  echo "→ API journeys (evidence: $EVIDENCE/api.jsonl)"
  python3 "$ROOT/scripts/verify_api.py" --base "$BASE" --evidence "$EVIDENCE" | tee "$EVIDENCE/api.log"
  echo "→ collect journeys against the simulators (evidence: $EVIDENCE/collect.jsonl)"
  python3 "$ROOT/scripts/verify_collect.py" --base "$BASE" --evidence "$EVIDENCE" \
    --compose "docker compose -f $ROOT/compose.yaml -p $PROJECT" | tee "$EVIDENCE/collect.log"
  echo "→ approval / VM 申請 / audit / token / RBAC journeys (evidence: $EVIDENCE/flow.jsonl)"
  python3 "$ROOT/scripts/verify_flow.py" --base "$BASE" --evidence "$EVIDENCE" \
    --compose "docker compose -f $ROOT/compose.yaml -p $PROJECT" | tee "$EVIDENCE/flow.log"
  echo "→ 配置下發 journeys: real Ansible over SSH to the fake hosts (evidence: $EVIDENCE/config.jsonl)"
  python3 "$ROOT/scripts/verify_config.py" --base "$BASE" --evidence "$EVIDENCE" \
    --compose "docker compose -f $ROOT/compose.yaml -p $PROJECT" | tee "$EVIDENCE/config.log"
  echo "→ 納管 / 負載 / 拓樸 journeys: real agents in the fake hosts, replay, 失聯, 7-day purge (evidence: $EVIDENCE/agent.jsonl)"
  python3 "$ROOT/scripts/verify_agent.py" --base "$BASE" --evidence "$EVIDENCE" \
    --compose "docker compose -f $ROOT/compose.yaml -p $PROJECT" | tee "$EVIDENCE/agent.log"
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
  compose exec -T db psql -U xcmdb -At -c \
    "select s.name, j.status, count(*) from collect_job j join collect_collectsource s on s.id = j.source_id group by 1, 2 order by 1, 2" \
    > "$EVIDENCE/db-jobs.txt"
  compose exec -T db psql -U xcmdb -At -c \
    "select action, count(*) from collect_changerecord group by action order by action" > "$EVIDENCE/db-changes.txt"
  compose exec -T db psql -U xcmdb -At -c \
    "select status, provisioner, count(*) from provision_vmrequest group by 1, 2 order by 1, 2" > "$EVIDENCE/db-vm-requests.txt"
  compose exec -T db psql -U xcmdb -At -c \
    "select action, count(*) from audit_auditlog group by action order by action" > "$EVIDENCE/db-audit.txt"
  compose exec -T db psql -U xcmdb -At -c \
    "select r.mode, r.status, h.status, count(*) from configmgmt_configrun r join configmgmt_configrunhost h on h.run_id = r.id group by 1, 2, 3 order by 1, 2, 3" \
    > "$EVIDENCE/db-config-runs.txt"
  echo "  db readback: $(tr '\n' ' ' < "$EVIDENCE/db-readback.txt")"
  echo "  jobs: $(tr '\n' ' ' < "$EVIDENCE/db-jobs.txt")"
  echo "  changes: $(tr '\n' ' ' < "$EVIDENCE/db-changes.txt")"
  echo "  vm requests: $(tr '\n' ' ' < "$EVIDENCE/db-vm-requests.txt")"
  echo "  audit: $(tr '\n' ' ' < "$EVIDENCE/db-audit.txt")"
  compose exec -T db psql -U xcmdb -At -c \
    "select managed_state, count(*) from inventory_resource group by 1 order by 1" > "$EVIDENCE/db-managed.txt"
  compose exec -T db psql -U xcmdb -At -c \
    "select count(*), min(at)::date, max(at)::date from agents_loadsample" > "$EVIDENCE/db-samples.txt"
  echo "  config runs (mode|run|host|n): $(tr '\n' ' ' < "$EVIDENCE/db-config-runs.txt")"
  echo "  納管: $(tr '\n' ' ' < "$EVIDENCE/db-managed.txt")  負載紀錄 (n|from|to): $(cat "$EVIDENCE/db-samples.txt")"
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
