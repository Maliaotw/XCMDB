# Assign a business line

Users move a resource to another 業務線 node or owner, only inside the nodes where they may change resources.

## Sub-features

- `assign.within`: ops moves a 支付 resource to 支付 / 風控 / prod.
- `assign.hidden`: assigning to a node outside the caller's view is a 400 identical to a missing node, naming nothing.
- `assign.visible-no-change`: a node the caller can see but not change is 403.
- `assign.readonly`: viewer cannot write (403).

## How to get to it (user POV)

資源清單 → 指派 on a row, or 指派業務線 in the detail drawer.

## Driving it with verify_api.py

Preconditions: baseline.

- `PATCH /api/v1/resources/<vm> {"node": <支付/風控/prod>}` as ops → 200; read back as admin → same node; then restore.
- `PATCH … {"node": <會員>}` as ops → 400, body contains no 會員.
- `PATCH … {"remark": "x"}` as viewer → 403.

## Gotchas

- `assign.visible-no-change` needs a user bound as viewer at the company and ops at a line; the seed has none, so it is covered by `backend/tests/test_writes.py`, not by this run.
