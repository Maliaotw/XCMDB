# Business-line scope

What a user sees depends on where their role is bound in the 業務線樹.

## Sub-features

- `scope.dashboard`: ops sees 147 resources and only 支付; admin sees 593 and 54 未歸屬.
- `scope.tree`: ops's tree shows the company greyed out and only 支付 under it; no 未歸屬 entry.
- `scope.detail`: an out-of-scope resource is 404; an out-of-scope server in a VM's chain is masked.
- `scope.platform`: ops can read IDCs and racks but cannot create or change them.

## How to get to it (user POV)

儀表板, 資源清單 (left tree), 機房與機櫃; log in as different demo users.

## Driving it with verify_api.py and Playwright

Preconditions: baseline.

- `GET /api/v1/dashboard/summary` as ops → total 147, `unassigned` null, `by_line` = [支付].
- `GET /api/v1/business-nodes/tree` as ops → one root, `accessible: false`, children [支付].
- e2e `ops only sees the 支付 line…` → tree has 支付, not 會員; screenshot `ops-resources.png`.
- `POST /api/v1/idcs` as ops → 403.

## Gotchas

- Counts assume the fixed seed (`--seed 20261223`). A changed seed changes 147 and 54.
