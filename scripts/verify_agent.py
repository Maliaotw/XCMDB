#!/usr/bin/env python3
"""Prove phase 5 (納管狀態、負載、拓樸) on a running stack.

    python3 scripts/verify_agent.py --base http://localhost:18080 --evidence verify-evidence/<run> \
        --compose "docker compose -f compose.yaml -p xcmdb-verify"

Journeys (each maps to a 驗收 line of the plan, or to the design):
  1. seed: 40 agents, 2 deliberately lost; ops only sees 支付's agents, viewer sees all
  2. the 5 fake hosts run the real xcmdb-agent: each becomes 已納管, with sshd and port 22 read back
  3. signing with the agent's own code: a report is accepted; the same request again is refused
     (replay); a timestamp more than 5 minutes off is refused (驗收 1); a revoked key is refused
  4. stop one fake host → its host turns 失聯 after the lost threshold; start it → 已納管 again (驗收 2)
  5. a load sample 8 days old is purged, a 6-day-old one is kept (驗收 2)
  6. topology API: 支付's network view masks the switches it can't see; scope holds in every view
  7. the audit trail has the agent's 註冊 and 撤銷
Stdlib only (plus agent/xcmdb_agent/signing.py, the real agent's signer).
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))
from verify_api import RESULTS, Client, expect, find_node  # noqa: E402
from xcmdb_agent import signing  # noqa: E402

REPORT = "/api/v1/agent/report"
FAKE = ["pay-api-prod-web-01", "pay-api-prod-web-02", "pay-api-prod-web-03", "pay-api-staging-web-01", "pay-api-staging-web-02"]


def sample_report() -> dict:
    return {
        "hostname": "verify",
        "agent_version": "verify",
        "interval": 60,
        "load": {"cpu_percent": 5.0, "load1": 0.1, "load5": 0.1, "load15": 0.1, "mem_total": 1024, "mem_used": 512, "mem_percent": 50.0},
        "processes": [{"pid": 1, "name": "init", "cpu_percent": 0.0, "mem_percent": 0.1}],
        "listening": [{"proto": "tcp", "address": "0.0.0.0", "port": 22}],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--compose", required=True)
    ap.add_argument("--lost-wait", type=float, default=120, help="seconds to wait for 失聯 (lost threshold + sweep)")
    args = ap.parse_args()
    ev = Path(args.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    log = ev / "agent.jsonl"
    compose = shlex.split(args.compose)
    new = lambda: Client(args.base, log)  # noqa: E731
    admin, ops, viewer = new().login("admin"), new().login("ops"), new().login("viewer")

    def sh(*cmd: str) -> str:
        out = subprocess.run([*compose, *cmd], capture_output=True, text=True)
        return out.stdout

    def psql(sql: str) -> str:
        return sh("exec", "-T", "db", "psql", "-U", "xcmdb", "-At", "-c", sql).strip()

    def post_signed(key_id: str, secret: str, body: dict, *, now: float | None = None, headers: dict | None = None):
        raw = json.dumps(body).encode()
        hdrs = headers or signing.headers(key_id, secret, "POST", REPORT, raw, now=now)
        req = urllib.request.Request(args.base + REPORT, data=raw, method="POST", headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                status, payload = res.status, json.loads(res.read() or b"null")
        except urllib.error.HTTPError as err:
            status, payload = err.code, json.loads(err.read() or b"null")
        with log.open("a") as f:
            f.write(json.dumps({"method": "POST", "path": REPORT, "signed_ts": hdrs["X-XCMDB-Timestamp"],
                                "nonce": hdrs["X-XCMDB-Nonce"], "status": status, "response": payload}, ensure_ascii=False) + "\n")
        return status, payload, hdrs

    def agents(c: Client, **params) -> list[dict]:
        q = "&".join(f"{k}={v}" for k, v in {"page_size": 100, **params}.items())
        _, _, body = c.call("GET", f"/api/v1/agents?{q}")
        return body["results"]

    def resource_state(name: str) -> str:
        _, _, body = admin.call("GET", f"/api/v1/resources?q={name}")
        return next(r["managed_state"] for r in body["results"] if r["name"] == name)

    # 1. seed ------------------------------------------------------------------------------------
    # Revoked keys don't count, so the script can be re-run on the same stack.
    everyone = [a for a in agents(viewer) if not a["revoked_at"]]
    mine = [a for a in agents(ops) if not a["revoked_at"]]
    expect(len(everyone) == 40, "seed: viewer (全公司唯讀) sees all 40 agents", len(everyone))
    expect(mine and all((a["node_label"] or "").startswith("支付") for a in mine) and len(mine) < 40,
           "seed: ops only sees 支付's agents", len(mine))
    lost = agents(admin, resource__managed_state="lost")
    expect(len(lost) == 2, "seed: two hosts are deliberately 失聯", [a["resource_name"] for a in lost])

    # 2. real agents in the fake hosts -------------------------------------------------------------
    deadline = time.monotonic() + 120
    states: dict = {}
    while time.monotonic() < deadline:
        states = {a["resource_name"]: a["state"] for a in agents(admin, search="-web-") if a["resource_name"] in FAKE}
        if len(states) == 5 and set(states.values()) == {"managed"}:
            break
        time.sleep(3)
    expect(set(states.values()) == {"managed"} and len(states) == 5, "real agents: all 5 fake hosts are 已納管", states)
    real = next(a for a in agents(ops, search="pay-api-prod-web-01"))
    _, _, detail = ops.call("GET", f"/api/v1/agents/{real['id']}")
    expect(detail["agent_version"] == "2.0.0" and any(p["name"] == "sshd" for p in detail["processes"]),
           "real agent: reports its version and sshd among the top processes", detail["agent_version"], [p["name"] for p in detail["processes"]])
    expect(any(l["port"] == 22 for l in detail["listening"]), "real agent: port 22 is listening", detail["listening"])
    _, _, series = ops.call("GET", f"/api/v1/agents/{real['id']}/samples?hours=1")
    expect(len(series["points"]) >= 1, "real agent: its load curve has points", len(series["points"]))

    # 3. signing, replay, timestamp, revoke --------------------------------------------------------
    _, _, tree = admin.call("GET", "/api/v1/business-nodes/tree")
    pay = find_node(tree["nodes"], ["青石網路", "支付"])["id"]
    _, _, cand = ops.call("GET", f"/api/v1/resources?node={pay}&kind=vm&managed_state=unmanaged&page_size=50")
    target = next(r for r in cand["results"] if r["name"] not in FAKE)
    status, _, created = ops.call("POST", "/api/v1/agents", {"resource": target["id"]})
    expect(status == 201 and len(created.get("secret", "")) == 64, "ops registers an agent on a 支付 host; secret shown once", status)
    _, _, listed = ops.call("GET", f"/api/v1/agents/{created['id']}")
    expect("secret" not in listed, "the secret is never shown again", list(listed))
    key, secret = created["key_id"], created["secret"]
    s1, p1, hdrs = post_signed(key, secret, sample_report())
    expect(s1 == 200 and p1["state"] == "managed", "signed report is accepted → 已納管", s1, p1)
    s2, p2, _ = post_signed(key, secret, sample_report(), headers=hdrs)
    expect(s2 == 401 and "nonce" in p2["detail"], "驗收：the same request again is refused (replay)", s2, p2)
    for off in (-301, 301):
        s3, p3, _ = post_signed(key, secret, sample_report(), now=time.time() + off)
        expect(s3 == 401 and "時間戳" in p3["detail"], f"驗收：a timestamp {off:+d}s off is refused", s3, p3)
    s4, p4, _ = post_signed(key, "wrong-secret", sample_report())
    expect(s4 == 401 and p4["detail"] == "簽章不符", "a wrong secret is refused", s4, p4)
    status, _, _ = viewer.call("DELETE", f"/api/v1/agents/{created['id']}")
    expect(status == 403, "viewer can't revoke", status)
    status, _, _ = ops.call("DELETE", f"/api/v1/agents/{created['id']}")
    expect(status == 204, "ops revokes the agent", status)
    s5, _, _ = post_signed(key, secret, sample_report())
    expect(s5 == 401, "a revoked key is refused", s5)
    expect(resource_state(target["name"]) == "unmanaged", "revoked → the host is 未納管 again", resource_state(target["name"]))

    # 4. stop a fake host → 失聯 → start → 已納管 ------------------------------------------------
    sh("stop", "fakehost-5")
    t0 = time.monotonic()
    state = ""
    while time.monotonic() - t0 < args.lost_wait:
        state = resource_state("pay-api-staging-web-02")
        if state == "lost":
            break
        time.sleep(3)
    expect(state == "lost", f"驗收：a stopped agent turns 失聯 ({time.monotonic() - t0:.0f}s, threshold from AGENT_LOST_SECONDS)", state)
    sh("start", "fakehost-5")
    t0 = time.monotonic()
    while time.monotonic() - t0 < 90:
        state = resource_state("pay-api-staging-web-02")
        if state == "managed":
            break
        time.sleep(3)
    expect(state == "managed", "started again → 已納管", state)

    # 5. 7-day retention ---------------------------------------------------------------------------
    sim = next(a for a in everyone if a["state"] == "managed" and a["resource_name"] not in FAKE)
    base = "cpu_percent, load1, load5, load15, mem_percent, mem_used, mem_total"
    for days in (8, 6):
        psql(f"insert into agents_loadsample (agent_id, at, {base}) values ({sim['id']}, now() - interval '{days} days', 1, 0, 0, 0, 1, 1, 2)")
    before = psql(f"select count(*) from agents_loadsample where agent_id = {sim['id']} and at < now() - interval '5 days'")
    out = sh("exec", "-T", "backend", "python", "manage.py", "agent_sweep")
    after = psql(f"select count(*) from agents_loadsample where agent_id = {sim['id']} and at < now() - interval '5 days'")
    oldest = psql("select coalesce(max(extract(epoch from now() - at) / 86400), 0)::int from agents_loadsample")
    expect(before == "2" and after == "1" and int(oldest) <= 7, "驗收：samples older than 7 days are purged, a 6-day one stays",
           before, after, oldest, out.strip())

    # 6. topology ----------------------------------------------------------------------------------
    _, _, net = ops.call("GET", "/api/v1/topology/network")
    masked = [n for n in net["nodes"] if n["type"] == "masked"]
    expect(masked and not any(n["label"].startswith("sw-") for n in net["nodes"]),
           "topology: ops sees its servers' uplinks as 範圍外的設備, never the switch names", len(masked))
    _, _, biz = ops.call("GET", "/api/v1/topology/business")
    res = [n["label"] for n in biz["nodes"] if n["type"] == "resource"]
    others = ("member-", "sso-", "content-", "reco-", "dwh-", "report-", "dc-net", "virt-", "esxi-")
    expect(res and not any(r.startswith(others) for r in res), "topology: ops' business view has no other line's resources", len(res))
    _, _, virt = admin.call("GET", "/api/v1/topology/virtualization")
    expect(len(virt["nodes"]) >= 300 and not virt["truncated"], "topology: admin's virtualization view has ~330 nodes", len(virt["nodes"]))
    for view in ("network", "virtualization", "business", "cloud"):
        status, _, _ = Client(args.base, log).call("GET", f"/api/v1/topology/{view}")
        expect(status == 401, f"topology/{view} needs a login", status)

    # 7. audit -------------------------------------------------------------------------------------
    _, _, audit = admin.call("GET", "/api/v1/audit-logs?target_type=agent&page_size=50")
    actions = [r["action"] for r in audit["results"]]
    expect("agent_register" in actions and "agent_revoke" in actions, "audit: agent 註冊 and 撤銷 are recorded", actions)

    failed = [r for r in RESULTS if not r["ok"]]
    print(f"agent journeys: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    (ev / "agent-results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
