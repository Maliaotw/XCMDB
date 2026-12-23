---
name: verify-xcmdb
description: Prove XCMDB (Django API + Vue SPA behind nginx, seeded with the fictional company 青石網路) works the way a user sees it. Use after any change to the API, the SPA, permissions, migrations or seed data, before calling the work done; it launches an isolated stack, checks it, drives the API and the browser, and keeps evidence.
---

# Verify XCMDB

Generated per pstack's create-verification-skill (MIT, see docs/pstack-NOTICE.md). Read cold, mid-task.

## Launch

```bash
scripts/verify.sh launch          # docker compose -p xcmdb-verify, fresh volume, http://localhost:18080
```

- Ready means usable: `compose up --wait` returns only after Postgres is healthy and the backend health check passes (migrations and `seed_demo` run in the entrypoint before gunicorn starts).
- Isolated from the developer's own stack: project `xcmdb-verify`, ports `WEB_PORT=18080`, `DB_PORT=15433`. Override both to run two verifications side by side.
- `VERIFY_NO_BUILD=1` reuses existing images (faster when only scripts or tests changed).

## Doctor

```bash
scripts/verify.sh doctor
```

Read-only. Fails unless: `/api/healthz` is ok, the SPA serves `<title>XCMDB</title>`, `/api/schema` reports version `2.0.0-phase4`, and the backend log shows the seed made 598 resources. Run it first whenever anything looks off; a stack that fails doctor is not worth driving.

## Drive

```bash
scripts/verify.sh drive
```

1. API journeys: `scripts/verify_api.py` logs in as `admin`, `ops` (bound to 支付) and `viewer` (password `xcmdb-demo`) and walks every feature in `features/`. Stdlib only. It stops at the first failed check. Then `scripts/verify_collect.py` (phase 2, against the simulators) and `scripts/verify_flow.py` (phase 3: VM 申請 → 核准 → vcsim build, audit, tokens, roles; needs the vcsim cluster that verify_collect collected).
2. Browser journeys: Playwright `frontend/e2e/*.spec.ts` against the same stack. Stable handles: `data-testid` (`demo-ops`, `business-tree`, `unassigned`, `rack-<idc>-<rack>`, `slot-<U>`, `unit-<U>`, `device-node`, `device-submit`, `resource-table`, `stat-total`) and ARIA roles (`menuitem`, `dialog`, `textbox`).
   - No local browser? `PW_DOCKER=1` runs the specs in `zenika/alpine-chrome:with-node` with `PW_CHROMIUM_PATH`.
3. Database read-back: resource counts per kind, jobs, change records, VM requests and audit actions straight from Postgres.

## Evidence

Everything lands in `verify-evidence/<RUN_ID>/` (git-ignored, survives cleanup):

- `api.jsonl`: every request and response, one JSON per line. `api-summary.json`: each check and its result. `api.log`: the PASS/FAIL lines.
- `*.png`: screenshots at the moments that prove a journey (masked rack, racked device, 未歸屬 list).
- `e2e.log`, `db-readback.txt`.

Proof standards:
- Drive the real user path (HTTP through nginx, clicks in the SPA). No test-only endpoints or internal setters.
- For every write, read the value back from a second view (another user, the elevation, or the database).
- Permission checks need two users with different scopes. A check that only uses admin proves nothing about scope.
- Never weaken a journey to make it pass. If seed data lacks a precondition, the check fails and the reason goes in that feature's Gotchas.

## Cleanup

```bash
scripts/verify.sh cleanup         # compose -p xcmdb-verify down -v
```

Removes only the stack and volume this run created, never the developer's `xcmdb` stack and never the evidence. `scripts/verify.sh all` runs cleanup on exit even after a failure.

## Helpers

- `scripts/verify.sh [all|launch|doctor|drive|cleanup]`
- `scripts/verify_api.py --base <url> --evidence <dir>`
- `just verify` = `scripts/verify.sh all`

## Feature map

`features/README.md` indexes the user-facing features. A proof is incomplete if the map lists an entry point you did not drive. When you add a feature, add its file here and its journey to `verify_api.py` or the e2e specs.
