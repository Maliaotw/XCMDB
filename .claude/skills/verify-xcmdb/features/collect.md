# Collect (採集) and the change timeline

Admins run collection against the four simulators; the CMDB shows what changed, attributes new resources to business lines, and keeps AWS and 阿里雲 in one list.

## Sub-features

- `collect.run`: 立即採集 on each seeded source → job 成功, resources created.
- `collect.idempotent`: running again with an unchanged upstream writes zero change records.
- `collect.attribution`: business/service/env tags → that env node; name-prefix rule (`bastion-`) → 內部 IT / 機房網路 / prod; untagged → 未歸屬.
- `collect.cross-cloud`: AWS and 阿里雲 instances in `/cloud-instances` with identical fields; 雲資源 page shows both.
- `collect.drift`: after `sim_drift`, AWS shows 1 消失 + 1 新增 (auto-attributed to 會員), 阿里雲 1 消失 + 1 更新, vCenter 1 更新 (電源 on → off).
- `collect.retry`: an unreachable source fails after 3 attempts with each reason in the log; a setting problem (two sources on one account) fails on attempt 1.
- `collect.worker-lost`: killing the worker mid-run → the reaper re-queues → the job finishes on attempt 2.
- `collect.scope`: ops (支付) sees no platform sources, can't run them (404), and only sees changes of 支付 resources.

## How to get to it (user POV)

左邊選單「採集任務」→ 立即採集 → 點任務看日誌與這次的變更；「變更紀錄」看時間軸；「虛擬化」「雲資源」看結果。

## Driving it

- API: `scripts/verify_collect.py --base … --evidence … --compose "docker compose -f compose.yaml -p xcmdb-verify"` (run by `verify.sh drive`).
- Browser: `frontend/e2e/collect.spec.ts`.
- Simulated world changes: `docker compose exec worker python manage.py sim_drift`.

## Gotchas

- The worker-lost journey needs the verify stack's fast reaper (`COLLECT_STALE_SECONDS=15`, `COLLECT_REAP_INTERVAL=5`) and `COLLECT_ALLOW_DEBUG_DELAY=true`, which verify.sh exports. Never enable the debug delay elsewhere.
- vcsim keeps state in memory: restarting it loses the renamed VMs; rerun `sim-setup` (`docker compose up sim-setup`).
