#!/usr/bin/env python3
"""Prove phase 2 (採集與跨雲) on a running stack: real collectors against the simulators.

    python3 scripts/verify_collect.py --base http://localhost:18080 --evidence verify-evidence/<run> \
        --compose "docker compose -f compose.yaml -p xcmdb-verify"

Journeys (each maps to a 驗收 line of the plan):
  1. 立即採集 vCenter / iDRAC / AWS / 阿里雲 → every job 成功, resources created, business tags attributed
  2. the same runs again → zero changes (idempotent)
  3. AWS and 阿里雲 in one list with the same fields; ops sees only its line's changes
  4. sim_drift (terminate / launch / power off / release) → 消失, 新增 with auto-attribution, 更新
  5. unreachable source → 3 attempts, each reason logged, then 失敗; a setting problem fails at once
  6. worker killed mid-run → reaper re-queues → the job finishes (not stuck in 執行中)
Stdlib only; reuses verify_api.Client so every call lands in api.jsonl.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_api import RESULTS, Client, expect  # noqa: E402

ACTIVE = {"pending", "running"}


def wait_job(c: Client, job_id: int, timeout: float = 90, until=None) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        _, _, body = c.call("GET", f"/api/v1/jobs/{job_id}")
        if (until or (lambda j: j["status"] not in ACTIVE))(body):
            return body
        time.sleep(1)
    expect(False, f"job #{job_id} settles within {timeout}s", body.get("status"), body.get("log"))
    return body


def run_source(c: Client, source: dict) -> dict:
    status, _, job = c.call("POST", f"/api/v1/collect-sources/{source['id']}/run")
    expect(status == 202, f"立即採集 {source['name']} is accepted", status, job)
    return wait_job(c, job["id"])


def instance(c: Client, name: str) -> dict:
    _, _, body = c.call("GET", f"/api/v1/cloud-instances?search={name}&page_size=50")
    rows = [r for r in body["results"] if r["name"] == name]
    expect(len(rows) == 1, f"{name} is in the cloud list exactly once", [r["name"] for r in body["results"]])
    return rows[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--compose", required=True, help="docker compose command prefix for the stack under test")
    args = ap.parse_args()
    ev = Path(args.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    log = ev / "collect.jsonl"
    compose = shlex.split(args.compose)

    def new():
        return Client(args.base, log)

    admin = new().login("admin")
    _, _, body = admin.call("GET", "/api/v1/collect-sources?page_size=100")
    sources = {s["kind"]: s for s in body["results"]}
    expect(set(sources) == {"vcenter", "redfish", "aws", "aliyun"}, "seed has one source per simulator", list(sources))

    # 1 ── first collection from every simulator
    first = {kind: run_source(admin, src) for kind, src in sources.items()}
    for kind, job in first.items():
        expect(job["status"] == "succeeded", f"{kind} job 成功", job["status"], job["error"], job["log"])
        expect(job["stats"]["created"] > 0, f"{kind} created resources", job["stats"])
    pay = instance(admin, "pay-api-tokyo-01")
    expect(pay["node_label"] and "支付" in pay["node_label"], "AWS business=pay tag → 支付 / 支付 API / prod", pay["node_label"])
    expect(instance(admin, "tmp-tokyo-01")["node"] is None, "untagged EC2 stays 未歸屬")
    bastion = instance(admin, "bastion-sg-01")
    expect(bastion["node_label"] and "機房網路" in bastion["node_label"], "name-prefix rule beats missing tags", bastion["node_label"])
    ali = instance(admin, "pay-api-hk-01")
    expect(ali["provider"] == "aliyun" and "支付" in (ali["node_label"] or ""), "阿里雲 instance attributed by tags", ali)

    # 2 ── same upstream, second run: nothing changes
    _, _, before = admin.call("GET", "/api/v1/changes?page_size=1")
    for kind, src in sources.items():
        job = run_source(admin, src)
        s = job["stats"]
        expect(job["status"] == "succeeded" and s["created"] == s["updated"] == s["gone"] == s["restored"] == 0,
               f"{kind} second run has zero changes", s)
    _, _, after = admin.call("GET", "/api/v1/changes?page_size=1")
    expect(after["count"] == before["count"], "no new change records on an identical second run", before["count"], after["count"])

    # 3 ── one list for both clouds; scope follows the resource
    keys = {tuple(sorted(pay)), tuple(sorted(ali))}
    expect(len(keys) == 1, "AWS and 阿里雲 rows have identical fields")
    ops = new().login("ops")
    _, _, ops_sources = ops.call("GET", "/api/v1/collect-sources")
    expect(ops_sources["count"] == 0, "ops (支付) sees no platform-level sources", ops_sources["count"])
    status, _, _ = ops.call("POST", f"/api/v1/collect-sources/{sources['aws']['id']}/run")
    expect(status == 404, "ops cannot run a platform source (404, no existence leak)", status)
    _, _, ops_changes = ops.call("GET", "/api/v1/changes?page_size=200")
    names = [c["resource_name"] for c in ops_changes["results"]]
    expect(names and all(n.startswith(("pay", "settle", "risk", "支付")) for n in names), "ops sees only 支付 changes", names)

    # 4 ── the world changes
    out = subprocess.run([*compose, "exec", "-T", "worker", "python", "manage.py", "sim_drift"],
                         capture_output=True, text=True, check=True).stdout
    (ev / "sim-drift.txt").write_text(out)
    print("  sim_drift:", " / ".join(line for line in out.splitlines() if line))
    aws = run_source(admin, sources["aws"])
    expect(aws["stats"]["gone"] == 1 and aws["stats"]["created"] == 1 and aws["stats"]["assigned"] == 1,
           "AWS after drift: 1 gone, 1 new and auto-attributed", aws["stats"])
    gone = instance(admin, "tmp-tokyo-01")
    expect(gone["gone_at"] is not None, "terminated EC2 is marked 已消失 (row kept for history)", gone)
    new_inst = instance(admin, "member-api-tokyo-02")
    expect("會員" in (new_inst["node_label"] or ""), "new EC2 with business=member lands in 會員", new_inst["node_label"])
    _, _, gone_changes = admin.call("GET", f"/api/v1/changes?resource={gone['id']}")
    expect([c["action"] for c in gone_changes["results"]][:1] == ["gone"], "gone change recorded for that instance")
    ali_job = run_source(admin, sources["aliyun"])
    expect(ali_job["stats"]["gone"] == 1 and ali_job["stats"]["updated"] == 1, "阿里雲 after drift: 1 released, 1 stopped", ali_job["stats"])
    vc_job = run_source(admin, sources["vcenter"])
    expect(vc_job["stats"]["updated"] == 1, "vCenter after drift: 1 VM powered off", vc_job["stats"])
    _, _, vc_changes = admin.call("GET", f"/api/v1/changes?job={vc_job['id']}")
    diff = vc_changes["results"][0]["changes"][0]
    expect((diff["field"], diff["old"], diff["new"]) == ("power_state", "on", "off"), "VM change shows 電源 on → off", diff)

    # 5 ── an upstream that never answers: 3 attempts with reasons, then 失敗
    status, _, broken = admin.call("POST", "/api/v1/collect-sources", {
        "name": "verify-unreachable", "kind": "aws", "endpoint": "http://moto:1", "credential_env": "XCMDB_MOTO",
        "config": {"regions": ["ap-northeast-1"]}})
    expect(status == 201, "admin adds a source", status, broken)
    failed = run_source(admin, broken)
    expect(failed["status"] == "failed" and failed["attempts"] == 3, "unreachable source fails after 3 attempts", failed["status"], failed["attempts"])
    _, _, detail = admin.call("GET", f"/api/v1/jobs/{failed['id']}")
    expect(detail["log"].count("次失敗") == 3 and "不再重試" in detail["log"], "each attempt's reason is in the log", detail["log"])
    admin.call("PATCH", f"/api/v1/collect-sources/{broken['id']}", {"enabled": False})

    # 5b ── a setting problem fails at once, with the reason, instead of retrying 3 times
    status, _, dup = admin.call("POST", "/api/v1/collect-sources", {
        "name": "verify-same-account", "kind": "aliyun", "endpoint": "http://aliyun-sim:9000",
        "credential_env": "XCMDB_ALIYUN_SIM", "config": {"account_id": "sim-aliyun-0001"}})
    expect(status == 201, "admin adds a second source for the same Aliyun account", status, dup)
    dup_job = run_source(admin, dup)
    expect(dup_job["status"] == "failed" and dup_job["attempts"] == 1 and "只能設一個來源" in dup_job["error"],
           "same account twice fails on attempt 1 with the reason", dup_job["attempts"], dup_job["error"])
    admin.call("PATCH", f"/api/v1/collect-sources/{dup['id']}", {"enabled": False})

    # 6 ── kill the worker mid-run: the job must not stay 執行中
    status, _, slow = admin.call("POST", "/api/v1/collect-sources", {
        "name": "verify-slow-aliyun", "kind": "aliyun", "endpoint": "http://aliyun-sim:9000",
        "credential_env": "XCMDB_ALIYUN_SIM", "config": {"debug_delay_seconds": 20, "account_id": "sim-aliyun-slow"}})
    expect(status == 201, "admin adds a slow source (debug delay, verify stack only)", status, slow)
    _, _, job = admin.call("POST", f"/api/v1/collect-sources/{slow['id']}/run")
    wait_job(admin, job["id"], 30, until=lambda j: j["status"] == "running" and j["progress"] > 5)
    subprocess.run([*compose, "kill", "worker"], check=True, capture_output=True)
    print("  worker killed while job", job["id"], "was running")
    requeued = wait_job(admin, job["id"], 90, until=lambda j: j["status"] != "running")
    _, _, detail = admin.call("GET", f"/api/v1/jobs/{job['id']}")
    expect(requeued["status"] == "pending" and "worker 中斷" in detail["log"], "reaper re-queues the orphaned job", requeued["status"], detail["log"])
    subprocess.run([*compose, "start", "worker"], check=True, capture_output=True)
    done = wait_job(admin, job["id"], 120)
    expect(done["status"] == "succeeded" and done["attempts"] == 2, "job finishes on the restarted worker (attempt 2)", done["status"], done["attempts"])
    admin.call("PATCH", f"/api/v1/collect-sources/{slow['id']}", {"enabled": False})

    (ev / "collect-summary.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    print(f"{len(RESULTS)} collect checks passed; evidence in {ev}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
