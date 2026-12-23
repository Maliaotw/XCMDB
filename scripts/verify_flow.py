#!/usr/bin/env python3
"""Prove phase 3 (稽核、審批、VM 申請、權限管理) on a running stack, after verify_collect.py.

    python3 scripts/verify_flow.py --base http://localhost:18080 --evidence verify-evidence/<run> \
        --compose "docker compose -f compose.yaml -p xcmdb-verify"

Journeys (each maps to a 驗收 line of the plan):
  1. ops 申請 VM on the vcsim cluster → admin 核准 → the Celery worker builds it in vcsim →
     the VM is in 支付 / 支付 API / prod for ops; a second 核准 is 409; viewer / ops can't decide
  2. the next vCenter collect adopts the VM (still one row, still in 支付)
  3. 駁回 with a reason; 撤回
  4. the audit trail tells the story (create → submit → approve → provision) and the database
     refuses to UPDATE or DELETE audit rows
  5. API token: owner's scope ∩ the token's codes; can't change, can't mint tokens; revoked → 401
  6. 權限管理: custom role CRUD at the company node only; built-ins read-only; ops can't touch roles
Stdlib only; reuses verify_api.Client so every call lands in flow.jsonl.
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_api import RESULTS, Client, expect, find_node  # noqa: E402
from verify_collect import run_source  # noqa: E402


def wait_request(c: Client, rid: int, timeout: float = 90) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        _, _, body = c.call("GET", f"/api/v1/vm-requests/{rid}")
        if body["status"] not in ("pending", "provisioning"):
            return body
        time.sleep(1)
    expect(False, f"VM 申請 #{rid} settles within {timeout}s", body.get("status"), body.get("log"))
    return body


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--compose", required=True)
    args = ap.parse_args()
    ev = Path(args.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    log = ev / "flow.jsonl"
    compose = shlex.split(args.compose)
    new = lambda: Client(args.base, log)  # noqa: E731
    admin, ops, viewer = new().login("admin"), new().login("ops"), new().login("viewer")
    suffix = time.strftime("%H%M%S")

    _, _, tree = admin.call("GET", "/api/v1/business-nodes/tree")
    pay_prod = find_node(tree["nodes"], ["青石網路", "支付", "支付 API", "prod"])
    member_prod = find_node(tree["nodes"], ["青石網路", "會員", "會員 API", "prod"])
    _, _, clusters = admin.call("GET", "/api/v1/clusters?page_size=200")
    vcsim = [c for c in clusters["results"] if "vcsim" in c["vcenter_name"] and c["name"] != "（單機主機）"]
    expect(bool(vcsim), "the vcsim cluster was collected (run verify_collect.py first)", [c["vcenter_name"] for c in clusters["results"]])
    cluster = vcsim[0]

    # 1 ── 申請 → 核准 → vcsim 建機 ─────────────────────────────────────────────────────────────
    name = f"pay-verify-{suffix}"
    form = {"node": pay_prod["id"], "cluster": cluster["id"], "name": name, "cpu": 2, "memory_gb": 4, "disk_gb": 40,
            "network": "VM Network", "os": "ubuntu-24.04", "reason": "verify_flow"}
    status, _, req = ops.call("POST", "/api/v1/vm-requests", form)
    expect(status == 201 and req["status"] == "draft", "ops 建立 VM 申請草稿", status, req)
    status, _, bad = ops.call("POST", "/api/v1/vm-requests", form | {"node": member_prod["id"], "name": f"{name}-x"})
    expect(status == 400, "ops can't request in 會員 (node outside its scope)", status, bad)
    status, _, req = ops.call("POST", f"/api/v1/vm-requests/{req['id']}/submit")
    expect(status == 200 and req["status"] == "pending" and req["approval"], "送出 → 待核准 with an approval", status, req)
    approval = req["approval"]
    status, _, _ = viewer.call("POST", f"/api/v1/approvals/{approval}/approve")
    expect(status == 403, "viewer can't approve", status)
    status, _, _ = ops.call("POST", f"/api/v1/approvals/{approval}/approve")
    expect(status == 403, "ops can't approve (no approval.decide)", status)
    status, _, body = admin.call("POST", f"/api/v1/approvals/{approval}/approve", {"comment": "verify ok"})
    expect(status == 200 and body["status"] == "approved", "admin 核准", status, body)
    status, _, body = admin.call("POST", f"/api/v1/approvals/{approval}/approve")
    expect(status == 409, "the same approval can't be decided twice (409)", status, body)
    done = wait_request(ops, req["id"])
    expect(done["status"] == "done" and done["provisioner"] == "vsphere",
           "the worker built it in vcsim (provisioner vsphere) → 完成", done["status"], done["provisioner"], done.get("log"))
    _, _, vms = ops.call("GET", f"/api/v1/vms?search={name}")
    expect([v["name"] for v in vms["results"]] == [name] and vms["results"][0]["node"] == pay_prod["id"],
           "ops sees the new VM in 支付 / 支付 API / prod", vms["results"])
    uuid = done["vm_uuid"]

    # 2 ── the next vCenter collect adopts it ─────────────────────────────────────────────────────
    _, _, sources = admin.call("GET", "/api/v1/collect-sources?kind=vcenter")
    job = run_source(admin, sources["results"][0])
    expect(job["status"] == "succeeded", "vCenter collect after provisioning 成功", job["status"], job["error"])
    _, _, vms = admin.call("GET", f"/api/v1/vms?search={uuid}")
    expect(len(vms["results"]) == 1 and vms["results"][0]["node"] == pay_prod["id"],
           "still one row for the VM after collect, still in 支付 (adopted, not duplicated)", vms["results"])

    # 3 ── 駁回、撤回 ───────────────────────────────────────────────────────────────────────────
    _, _, r2 = ops.call("POST", "/api/v1/vm-requests", form | {"name": f"{name}-big", "cpu": 32})
    _, _, r2 = ops.call("POST", f"/api/v1/vm-requests/{r2['id']}/submit")
    status, _, _ = admin.call("POST", f"/api/v1/approvals/{r2['approval']}/reject", {"comment": "規格太大"})
    _, _, r2 = ops.call("GET", f"/api/v1/vm-requests/{r2['id']}")
    expect(status == 200 and r2["status"] == "rejected" and r2["decision_comment"] == "規格太大", "駁回 keeps the reason", r2)
    _, _, r3 = ops.call("POST", "/api/v1/vm-requests", form | {"name": f"{name}-later"})
    status, _, r3 = ops.call("POST", f"/api/v1/vm-requests/{r3['id']}/withdraw")
    expect(status == 200 and r3["status"] == "withdrawn", "申請人撤回草稿", status, r3)

    # 4 ── 稽核 ─────────────────────────────────────────────────────────────────────────────────
    _, _, logs = admin.call("GET", f"/api/v1/audit-logs?target_type=vmrequest&target_id={req['id']}&page_size=50")
    actions = [r["action"] for r in reversed(logs["results"])]
    expect(actions == ["create", "submit", "provision"], "audit: create → submit → provision on the request", actions)
    _, _, logs = admin.call("GET", f"/api/v1/audit-logs?target_type=approval&target_id={approval}")
    expect([r["action"] for r in logs["results"]] == ["approve"] and logs["results"][0]["actor_name"] == "示範管理員",
           "audit: one approve by 示範管理員", logs["results"])
    status, _, _ = ops.call("GET", "/api/v1/audit-logs")
    expect(status == 403, "ops has no audit.view", status)
    _, _, tl = ops.call("GET", f"/api/v1/timeline?resource={vms['results'][0]['id']}")
    expect({i["type"] for i in tl["items"]} == {"change"} and tl["items"], "ops timeline for the VM: change records only", tl)
    sql = "update audit_auditlog set actor_name='x' where id=(select max(id) from audit_auditlog)"
    out = subprocess.run([*compose, "exec", "-T", "db", "psql", "-U", "xcmdb", "-c", sql], capture_output=True, text=True)
    (ev / "db-audit-update.txt").write_text(out.stdout + out.stderr)
    expect(out.returncode != 0 and "只能新增" in out.stderr, "the database refuses UPDATE on audit rows", out.stderr)
    out = subprocess.run([*compose, "exec", "-T", "db", "psql", "-U", "xcmdb", "-c", "delete from audit_auditlog"],
                         capture_output=True, text=True)
    (ev / "db-audit-delete.txt").write_text(out.stdout + out.stderr)
    expect(out.returncode != 0 and "只能新增" in out.stderr, "the database refuses DELETE on audit rows", out.stderr)

    # 5 ── API Token ────────────────────────────────────────────────────────────────────────────
    status, _, tok = ops.call("POST", "/api/v1/me/tokens", {"name": "verify", "codes": ["resource.view"], "expires_in_days": 1})
    expect(status == 201 and tok["token"].startswith("xcmdb_"), "ops 建立 API Token (shown once)", status)
    bot = new()
    bot.token, bot.scheme = tok["token"], "Token"
    _, _, d = bot.call("GET", "/api/v1/dashboard/summary")
    _, _, o = ops.call("GET", "/api/v1/dashboard/summary")
    expect(d["total"] == o["total"] and [x["name"] for x in d["by_line"]] == ["支付"], "token reads exactly what ops reads (支付)", d.get("total"), o["total"])
    status, _, _ = bot.call("PATCH", f"/api/v1/resources/{vms['results'][0]['id']}", {"remark": "via token"})
    expect(status == 403, "token without resource.change can't write", status)
    status, _, _ = bot.call("POST", "/api/v1/me/tokens", {"name": "more", "codes": ["resource.view"]})
    expect(status == 403, "a token can't mint tokens", status)
    status, _, _ = ops.call("DELETE", f"/api/v1/me/tokens/{tok['id']}")
    status2, _, _ = bot.call("GET", "/api/v1/resources")
    expect(status == 204 and status2 == 401, "revoked token → 401", status, status2)

    # 6 ── 權限管理 ───────────────────────────────────────────────────────────────────────────
    status, _, role = admin.call("POST", "/api/v1/roles", {"code": f"v{suffix}", "name": "驗收唯讀", "permissions": ["resource.view"]})
    expect(status == 201, "admin 新增自訂角色", status, role)
    status, _, _ = ops.call("POST", "/api/v1/roles", {"code": f"o{suffix}", "name": "x", "permissions": ["resource.view"]})
    expect(status == 403, "ops can't create roles", status)
    _, _, roles = admin.call("GET", "/api/v1/roles")
    builtin = next(r for r in roles if r["code"] == "ops")
    status, _, _ = admin.call("PATCH", f"/api/v1/roles/{builtin['id']}", {"name": "x"})
    expect(status == 403, "built-in roles are read-only", status)
    _, _, users = admin.call("GET", "/api/v1/users")
    ops_id = next(u["id"] for u in users if u["username"] == "ops")
    _, _, eff = admin.call("GET", f"/api/v1/users/{ops_id}/permissions")
    expect("vm.request" in eff["scopes"] and "approval.decide" not in eff["scopes"], "ops effective permissions", sorted(eff["scopes"]))
    status, _, _ = admin.call("DELETE", f"/api/v1/roles/{role['id']}")
    expect(status == 204, "admin 刪除未使用的自訂角色", status)

    print(f"flow: {sum(r['ok'] for r in RESULTS)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
