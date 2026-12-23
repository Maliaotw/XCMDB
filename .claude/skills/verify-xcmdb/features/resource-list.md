# Unified resource list

One list for machine-room devices, VMs, AWS and Aliyun resources, filtered by any 業務線 node's subtree.

## Sub-features

- `resources.subtree`: `?node=<id>` returns the node and everything under it.
- `resources.mixed`: 支付 / 支付 API / prod contains idc, vcenter, aws and aliyun sources.
- `resources.filters`: repeated keys (`kind=vm&kind=server`), `q`, `ordering`, pagination.
- `resources.chain`: detail shows 機房 → 機櫃 → 實體機 → vCenter → 叢集 → ESXi → VM.
- `resources.unassigned`: admin can list `?unassigned=true`.

## How to get to it (user POV)

資源清單 → click a tree node → click a row (drawer); 未歸屬 at the bottom of the tree for company-level users.

## Driving it with verify_api.py and Playwright

Preconditions: baseline.

- `GET /api/v1/resources?node=<支付 API/prod>&page_size=200` as ops → sources = {idc, vcenter, aws, aliyun}; every `node_label` starts with `支付 / 支付 API / prod`.
- `GET /api/v1/resources?kind=vm&kind=server` → count = vm + server counts from the dashboard.
- `GET /api/v1/resources/<vm>` → chain ends vcenter, cluster, hypervisor, vm.
- e2e `admin sees every line and the 未歸屬 bucket` → screenshot `admin-unassigned.png`.

## Gotchas

- `kind[]=vm` (bracket style) is silently ignored by the backend; the SPA sends repeated keys.
