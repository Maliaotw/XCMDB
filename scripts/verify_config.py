#!/usr/bin/env python3
"""Prove phase 4 (配置管理：模板下發) on a running stack: real Ansible over SSH to the 5 fake hosts.

    python3 scripts/verify_config.py --base http://localhost:18080 --evidence verify-evidence/<run> \
        --compose "docker compose -f compose.yaml -p xcmdb-verify"

Journeys (each maps to a 驗收 line of the plan, or to the design):
  1. scope: viewer sees templates and runs but can't push (403); ops can't push to 會員 (400, like a
     node that doesn't exist); ops only sees 支付's 可下發主機
  2. dry-run on 支付 API / staging shows a diff per host and writes nothing (read back on the host)
  3. the same template pushed twice: the second run reports 沒有變更 on every host (驗收 1)
  4. prod: one fake host stopped → the push waits for 審批; ops/viewer can't approve; admin does →
     that host 連不上, the others change; host back up → re-run only the failed one → it changes,
     with the host-level variable override (驗收 3)
  5. re-run with an older version = rollback, read back on the host
  6. system-users template creates real accounts; sshd template passes `sshd -t`
  7. the audit trail has the push, the approval and the system's 下發結束
Stdlib only; reuses verify_api.Client so every call lands in config.jsonl.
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

NGINX = "/etc/nginx/http.d/xcmdb-app.conf"
STG = ("fakehost-4", "fakehost-5")  # pay-api-staging-web-01/02 (seed order)
PROD = ("fakehost-1", "fakehost-2", "fakehost-3")


def wait_run(c: Client, rid: int, timeout: float = 120) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        _, _, body = c.call("GET", f"/api/v1/config-runs/{rid}")
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(1)
    expect(False, f"下發 #{rid} finishes within {timeout}s", body.get("status"), body.get("log"))
    return body


def by_name(run: dict) -> dict:
    return {h["name"]: h for h in run["hosts"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--compose", required=True)
    args = ap.parse_args()
    ev = Path(args.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    log = ev / "config.jsonl"
    compose = shlex.split(args.compose)
    new = lambda: Client(args.base, log)  # noqa: E731
    admin, ops, viewer = new().login("admin"), new().login("ops"), new().login("viewer")

    def on_host(service: str, *cmd: str) -> tuple[int, str]:
        out = subprocess.run([*compose, "exec", "-T", service, *cmd], capture_output=True, text=True)
        return out.returncode, out.stdout

    def push(c: Client, version: int, node: int, mode: str):
        return c.call("POST", "/api/v1/config-runs", {"version": version, "node": node, "mode": mode})

    _, _, tree = admin.call("GET", "/api/v1/business-nodes/tree")
    pay_api = find_node(tree["nodes"], ["青石網路", "支付", "支付 API"])
    stg = find_node(tree["nodes"], ["青石網路", "支付", "支付 API", "staging"])
    prod = find_node(tree["nodes"], ["青石網路", "支付", "支付 API", "prod"])
    member = find_node(tree["nodes"], ["青石網路", "會員"])
    _, _, tpls = ops.call("GET", "/api/v1/config-templates")
    tpl = {t["code"]: t for t in tpls["results"]}
    expect(set(tpl) == {"nginx-site", "sshd-hardening", "system-users"}, "ops sees the 3 built-in templates", sorted(tpl))
    _, _, versions = ops.call("GET", f"/api/v1/config-templates/{tpl['nginx-site']['id']}/versions")
    v = {x["number"]: x["id"] for x in versions}
    expect(sorted(v) == [1, 2], "nginx-site has v1 and v2 (for the rollback)", sorted(v))

    # 1 ── scope ─────────────────────────────────────────────────────────────────────────────────
    _, _, vt = viewer.call("GET", f"/api/v1/config-templates/{tpl['nginx-site']['id']}")
    expect(vt["can_push"] is False and vt["can_edit"] is False, "viewer: template visible, no push / edit flags", vt)
    status, _, _ = push(viewer, v[1], stg["id"], "check")
    expect(status == 403, "viewer can't push (no config.push)", status)
    status, _, body = push(ops, v[1], member["id"], "check")
    expect(status == 400 and "node" in body.get("errors", {}), "ops can't push to 會員 (node not found for it)", status, body)
    _, _, hosts = ops.call("GET", "/api/v1/config-hosts?page_size=100")
    names = sorted(h["resource_name"] for h in hosts["results"])
    expect(len(names) == 5 and all(n.startswith("pay-api-") for n in names), "ops sees 支付's 5 可下發主機", names)
    status, _, _ = ops.call("POST", f"/api/v1/config-templates/{tpl['nginx-site']['id']}/versions",
                            {"content": "x", "dest": "/etc/x"})
    expect(status == 403, "ops can't change a 平台共用 template", status)

    # 2 ── dry-run writes nothing ────────────────────────────────────────────────────────────────
    status, _, run = push(ops, v[1], stg["id"], "check")
    expect(status == 201 and run["status"] == "queued" and not run["needs_approval"], "dry-run on staging is queued, no 審批", status, run)
    run = wait_run(ops, run["id"])
    hs = by_name(run)
    expect(run["status"] == "succeeded" and run["executor"] == "ansible", "dry-run finished with Ansible", run["status"], run["executor"], run["log"])
    expect(all(h["status"] == "changed" for h in hs.values()) and len(hs) == 2, "both staging hosts would change", {k: h["status"] for k, h in hs.items()})
    diff = hs["pay-api-staging-web-01"]["diff"]
    expect("+    client_max_body_size 20m;" in diff, "diff shows the 支付 line override (20m, not the 10m default)", diff[:400])
    rc, _ = on_host(STG[0], "test", "-e", NGINX)
    expect(rc != 0, "after the dry-run the file is still not on the host", rc)
    dry_id = run["id"]

    # 3 ── push twice → second time nothing changes (驗收 1) ─────────────────────────────────────
    status, _, real = ops.call("POST", f"/api/v1/config-runs/{dry_id}/promote")
    expect(status == 201 and real["mode"] == "apply" and real["parent"] == dry_id, "promote the dry-run to a real push", status, real)
    real = wait_run(ops, real["id"])
    expect(real["status"] == "succeeded" and real["stats"]["changed"] == 2, "first push changes 2 hosts", real["stats"], real["log"])
    rc, text = on_host(STG[0], "cat", NGINX)
    expect(rc == 0 and "client_max_body_size 20m;" in text and "server_name pay-api-staging-web-01;" in text,
           "read back on the host: rendered for that host", text[:300])
    status, _, again = push(ops, v[1], stg["id"], "apply")
    again = wait_run(ops, again["id"])
    expect(again["status"] == "succeeded" and {h["status"] for h in again["hosts"]} == {"ok"},
           "second push of the same template: every host 沒有變更", [h["status"] for h in again["hosts"]])

    # 4 ── prod, 審批, one host down, re-run only the failed one (驗收 3) ───────────────────────────
    subprocess.run([*compose, "stop", PROD[2]], check=True, capture_output=True)
    status, _, pr = push(ops, v[1], prod["id"], "apply")
    expect(status == 201 and pr["status"] == "awaiting_approval" and pr["approval"], "real push to prod waits for 審批", status, pr)
    status, _, _ = ops.call("POST", f"/api/v1/approvals/{pr['approval']}/approve", {})
    expect(status == 403, "ops can't approve its own push", status)
    status, _, _ = viewer.call("POST", f"/api/v1/approvals/{pr['approval']}/approve", {})
    expect(status == 403, "viewer can't approve", status)
    status, _, _ = admin.call("POST", f"/api/v1/approvals/{pr['approval']}/approve", {"comment": "verify_config"})
    expect(status == 200, "admin approves", status)
    pr = wait_run(ops, pr["id"])
    hs = by_name(pr)
    expect(pr["status"] == "partial", "one host down → 部分失敗", pr["status"], pr["log"])
    expect(hs["pay-api-prod-web-03"]["status"] == "unreachable", "the stopped host is 連不上", hs["pay-api-prod-web-03"])
    expect(hs["pay-api-prod-web-01"]["status"] == "changed" and hs["pay-api-prod-web-02"]["status"] == "changed",
           "the other two changed", {k: h["status"] for k, h in hs.items()})
    rc, text = on_host(PROD[0], "cat", NGINX)
    expect("server 127.0.0.1:8001;" in text, "prod env override (upstream 8000 + 8001) landed on web-01", text[:300])
    subprocess.run([*compose, "start", PROD[2]], check=True, capture_output=True)
    for _ in range(30):
        if on_host(PROD[2], "true")[0] == 0 and on_host(PROD[2], "test", "-s", "/root/.ssh/authorized_keys")[0] == 0:
            break
        time.sleep(1)
    time.sleep(2)  # sshd up
    status, _, re = ops.call("POST", f"/api/v1/config-runs/{pr['id']}/rerun", {"only_failed": True})
    expect(status == 201 and [h["name"] for h in re["hosts"]] == ["pay-api-prod-web-03"], "re-run only the failed host", status, re)
    expect(re["status"] == "awaiting_approval", "a prod re-run is approved again", re["status"])
    admin.call("POST", f"/api/v1/approvals/{re['approval']}/approve", {})
    re = wait_run(ops, re["id"])
    expect(re["status"] == "succeeded" and re["hosts"][0]["status"] == "changed", "web-03 now changes", re["status"], re["log"])
    rc, text = on_host(PROD[2], "cat", NGINX)
    expect("server_name pay-api.qingshi.example;" in text, "host-level override (server_name) on web-03", text[:300])

    # 5 ── rollback = re-run an older version ───────────────────────────────────────────────────
    status, _, up = push(ops, v[2], stg["id"], "apply")
    up = wait_run(ops, up["id"])
    rc, text = on_host(STG[0], "cat", NGINX)
    expect(up["status"] == "succeeded" and "gzip on;" in text, "v2 adds gzip on the host", up["status"], text[:300])
    status, _, back = ops.call("POST", f"/api/v1/config-runs/{up['id']}/rerun", {"only_failed": False, "version": v[1]})
    back = wait_run(ops, back["id"])
    rc, text = on_host(STG[0], "cat", NGINX)
    expect(back["status"] == "succeeded" and back["version_number"] == 1 and "gzip" not in text,
           "re-run with v1 rolls the file back", back["status"], text[:300])
    expect("-    gzip on;" in by_name(back)["pay-api-staging-web-01"]["diff"], "rollback diff removes gzip", back["hosts"][0]["diff"][:300])

    # 6 ── users + sshd templates ───────────────────────────────────────────────────────────────
    _, _, uv = ops.call("GET", f"/api/v1/config-templates/{tpl['system-users']['id']}/versions")
    status, _, ur = push(ops, uv[0]["id"], stg["id"], "apply")
    ur = wait_run(ops, ur["id"])
    rc, text = on_host(STG[1], "id", "deploy")
    expect(ur["status"] == "succeeded" and rc == 0, "system-users created deploy on the host", ur["status"], text, ur["log"])
    rc, text = on_host(STG[1], "grep", "^monitor:", "/etc/passwd")
    expect(rc == 0 and "nologin" in text, "monitor has /sbin/nologin", text)
    _, _, sv = ops.call("GET", f"/api/v1/config-templates/{tpl['sshd-hardening']['id']}/versions")
    status, _, sr = push(ops, sv[0]["id"], pay_api["id"], "check")
    sr = wait_run(ops, sr["id"])
    expect(sr["status"] == "succeeded" and len(sr["hosts"]) == 5, "sshd dry-run on the whole 支付 API (5 hosts, prod too, no 審批)", sr["status"], len(sr["hosts"]))
    status, _, sa = push(ops, sv[0]["id"], stg["id"], "apply")
    sa = wait_run(ops, sa["id"])
    rc, text = on_host(STG[1], "cat", "/etc/ssh/sshd_config.d/50-xcmdb.conf")
    expect(sa["status"] == "succeeded" and "MaxAuthTries 3" in text, "sshd snippet passed sshd -t and landed", sa["status"], text)

    # 7 ── audit ─────────────────────────────────────────────────────────────────────────────────
    _, _, audit = admin.call("GET", f"/api/v1/audit-logs?target_type=configrun&target_id={pr['id']}")
    actions = {r["action"] for r in audit["results"]}
    expect({"config_run", "config_done"} <= actions, "audit has the push and the system's 下發結束", actions)
    _, _, ap_audit = admin.call("GET", f"/api/v1/audit-logs?target_type=approval&target_id={pr['approval']}")
    expect(any(r["action"] == "approve" for r in ap_audit["results"]), "audit has the approval", ap_audit["results"])

    print(f"config journeys: {sum(r['ok'] for r in RESULTS)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
