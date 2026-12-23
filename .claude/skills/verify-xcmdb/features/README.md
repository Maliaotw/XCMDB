# XCMDB verification map

The maintained source for what "works" means, from the user's side. Read this, then the feature file.

## Baseline

- Stack from `scripts/verify.sh launch` at `http://localhost:18080`, fresh database, seed `青石網路`: 598 resources (incl. one VM built by a seeded VM 申請 and 5 config-push fake hosts), 54 未歸屬, 5 lines, 3 IDC, 12 racks.
- Agents: 40 (5 real xcmdb-agents inside the fake hosts, 33 from `agent-sim`, 2 deliberately 失聯); 182 links (core → agg → ToR → servers). The verify stack uses AGENT_INTERVAL=5, AGENT_LOST_SECONDS=20.
- Config push: 5 fake SSH hosts (pay-api prod ×3, staging ×2), 3 built-in templates (nginx-site v1/v2, sshd-hardening, system-users).
- Four collect sources, one per simulator (vcsim, Redfish mockup, moto, 模擬阿里雲), all platform-level; `sim-setup` has tagged and renamed things in moto and vcsim.
- Users (password `xcmdb-demo`): `admin` = admin @ company, `ops` = ops @ 支付, `viewer` = viewer @ company.
- Restore what you change: reassignments go back, racked test devices are deleted by admin.

## Features

| ID | File | Checked by |
| --- | --- | --- |
| auth | [auth-session.md](auth-session.md) | verify_api.py |
| scope | [scope.md](scope.md) | verify_api.py, e2e |
| resources | [resource-list.md](resource-list.md) | verify_api.py, e2e |
| assign | [assign.md](assign.md) | verify_api.py |
| rack | [rack-elevation.md](rack-elevation.md) | verify_api.py, e2e |
| collect | [collect.md](collect.md) | verify_collect.py, e2e |
| approvals | [approvals.md](approvals.md) | verify_flow.py, e2e |
| config | [config.md](config.md) | verify_config.py, e2e |
| agents | [agents.md](agents.md) | verify_agent.py, e2e |
| topology | [topology.md](topology.md) | verify_agent.py, e2e |

## Reporting

Report each feature as verified, failed (with the command and output) or not reachable (with the unmet precondition). Never report an entry point as verified through a different one.
