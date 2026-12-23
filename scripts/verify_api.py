#!/usr/bin/env python3
"""Drive the XCMDB API the way the SPA does and record evidence.

    python3 scripts/verify_api.py --base http://localhost:18080 --evidence verify-evidence/<run>

Stdlib only. Exits non-zero on the first broken journey. Every request and response is written
to <evidence>/api.jsonl so the proof outlives the run.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

PASSWORD = "xcmdb-demo"


class Client:
    def __init__(self, base: str, log: Path):
        self.base = base.rstrip("/")
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.token: str | None = None
        self.scheme = "Bearer"  # "Token" for an API token
        self.log = log

    def call(self, method: str, path: str, body=None, *, raw: str | None = None, ctype="application/json", cookie=None):
        data = raw.encode() if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", ctype)
        if self.token:
            req.add_header("Authorization", f"{self.scheme} {self.token}")
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with self.opener.open(req, timeout=15) as res:
                status, headers, text = res.status, dict(res.headers), res.read().decode()
        except urllib.error.HTTPError as err:
            status, headers, text = err.code, dict(err.headers), err.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text[:200]
        with self.log.open("a") as f:
            f.write(json.dumps({"method": method, "path": path, "body": body, "status": status,
                                "content_type": headers.get("Content-Type"), "response": payload},
                               ensure_ascii=False) + "\n")
        return status, headers, payload

    def login(self, username: str):
        status, _, body = self.call("POST", "/api/v1/auth/login", {"username": username, "password": PASSWORD})
        expect(status == 200, f"login {username}", status, body)
        self.token = body["access"]
        return self

    def refresh_cookie(self) -> str | None:
        return next((c.value for c in self.jar if c.name == "xcmdb_refresh"), None)


RESULTS: list[dict] = []


def expect(ok: bool, what: str, *got):
    RESULTS.append({"check": what, "ok": bool(ok)})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {what}" + ("" if ok else f" -> {got}"))
    if not ok:
        raise SystemExit(1)


def find_node(tree_nodes, path_names):
    nodes = tree_nodes
    node = None
    for name in path_names:
        node = next(n for n in nodes if n["name"] == name)
        nodes = node["children"]
    return node


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:18080")
    ap.add_argument("--evidence", default="verify-evidence/manual")
    args = ap.parse_args()
    ev = Path(args.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    log = ev / "api.jsonl"
    log.unlink(missing_ok=True)
    new = lambda: Client(args.base, log)  # noqa: E731

    # auth-required: every API answers 401 problem+json without a token
    for path in ["/api/v1/resources", "/api/v1/racks", "/api/v1/business-nodes/tree", "/api/v1/users"]:
        status, headers, _ = new().call("GET", path)
        expect(status == 401 and headers.get("Content-Type", "").startswith("application/problem+json"),
               f"auth-required {path}", status)

    admin, ops, viewer = new().login("admin"), new().login("ops"), new().login("viewer")

    # scope-dashboard
    _, _, a = admin.call("GET", "/api/v1/dashboard/summary")
    _, _, o = ops.call("GET", "/api/v1/dashboard/summary")
    expect(a["total"] == 593 and a["unassigned"] == 54, "admin dashboard: 593 resources, 54 unassigned", a["total"], a["unassigned"])
    expect(o["total"] == 147 and o["unassigned"] is None and [x["name"] for x in o["by_line"]] == ["支付"],
           "ops dashboard: only 支付, no unassigned", o["total"], o["unassigned"], o["by_line"])

    # scope-tree
    _, _, tree = ops.call("GET", "/api/v1/business-nodes/tree")
    [root] = tree["nodes"]
    expect(not root["accessible"] and [c["name"] for c in root["children"]] == ["支付"] and tree["unassigned_count"] is None,
           "ops tree: greyed company, only 支付")
    _, _, admin_tree = admin.call("GET", "/api/v1/business-nodes/tree")
    member = find_node(admin_tree["nodes"], ["青石網路", "會員"])
    pay_prod = find_node(admin_tree["nodes"], ["青石網路", "支付", "支付 API", "prod"])
    risk_prod = find_node(admin_tree["nodes"], ["青石網路", "支付", "風控", "prod"])

    # resource-list: subtree filter mixes all four sources
    _, _, page = ops.call("GET", f"/api/v1/resources?node={pay_prod['id']}&page_size=200")
    sources = {r["source"] for r in page["results"]}
    expect(page["count"] > 0 and sources == {"idc", "vcenter", "aws", "aliyun"},
           "支付 API / prod lists machine-room, vCenter, AWS and Aliyun resources together", sources)
    expect(all(r["node_label"].startswith("支付 / 支付 API / prod") for r in page["results"]), "every row is inside the subtree")
    _, _, kinds = ops.call("GET", "/api/v1/resources?kind=vm&kind=server&page_size=1")
    expect(kinds["count"] == o["by_kind"][0]["count"] + next(k["count"] for k in o["by_kind"] if k["key"] == "vm"),
           "repeated-key filter kind=vm&kind=server", kinds["count"])

    # resource-detail: chain from rack to VM, out-of-scope host masked for ops
    _, _, vms = ops.call("GET", "/api/v1/resources?kind=vm&page_size=1")
    vm_id = vms["results"][0]["id"]
    _, _, detail_admin = admin.call("GET", f"/api/v1/resources/{vm_id}")
    _, _, detail_ops = ops.call("GET", f"/api/v1/resources/{vm_id}")
    expect([h["type"] for h in detail_admin["chain"]][-4:] == ["vcenter", "cluster", "hypervisor", "vm"], "VM chain ends vCenter → cluster → ESXi → VM")
    host = next((h for h in detail_ops["chain"] if h["type"] == "device"), None)
    expect(host is None or (host["resource_id"] is None and host["id"] is None), "ops sees the ESXi server masked", host)

    # assign: within line ok, out of scope looks like a missing node
    status, _, body = ops.call("PATCH", f"/api/v1/resources/{vm_id}", {"node": risk_prod["id"]})
    expect(status == 200 and body["node_label"] == "支付 / 風控 / prod", "ops reassigns inside 支付", status)
    _, _, readback = admin.call("GET", f"/api/v1/resources/{vm_id}")
    expect(readback["node"] == risk_prod["id"], "reassignment read back as admin")
    ops.call("PATCH", f"/api/v1/resources/{vm_id}", {"node": detail_admin["node"]})
    status, _, body = ops.call("PATCH", f"/api/v1/resources/{vm_id}", {"node": member["id"]})
    expect(status == 400 and "會員" not in json.dumps(body, ensure_ascii=False), "ops cannot assign to 會員; reply names nothing", status)
    status, _, _ = viewer.call("PATCH", f"/api/v1/resources/{vm_id}", {"remark": "x"})
    expect(status == 403, "viewer cannot write", status)

    # rack-elevation: masking, U clash, rack + readback + unrack
    _, _, racks = ops.call("GET", "/api/v1/racks?search=A01&page_size=50")
    rack = next(r for r in racks["results"] if r["idc_name"] == "台北內湖" and r["name"] == "A01")
    _, _, elev = ops.call("GET", f"/api/v1/racks/{rack['id']}/elevation")
    masked = [u for u in elev["units"] if u["masked"]]
    expect(masked and all(u["name"] is None and u["device"] is None for u in masked), "elevation masks other lines' devices")
    taken = masked[0]["u_start"]
    status, _, body = ops.call("POST", "/api/v1/devices", {"name": "verify-probe", "sn": f"VERIFY-{time.time_ns()}",
                               "device_kind": "server", "rack": rack["id"], "u_start": taken, "node": pay_prod["id"]})
    expect(status == 400 and "u_start" in body.get("errors", {}), "taken U is refused with a field error", status, body)
    sn = f"VERIFY-{time.time_ns()}"
    status, _, dev = ops.call("POST", "/api/v1/devices", {"name": "verify-rack-41", "sn": sn, "device_kind": "server",
                              "rack": rack["id"], "u_start": 41, "u_height": 1, "node": pay_prod["id"]})
    expect(status == 201, "ops racks a server at U41", status, dev)
    _, _, elev2 = ops.call("GET", f"/api/v1/racks/{rack['id']}/elevation")
    expect(any(u["u_start"] == 41 and u["name"] == "verify-rack-41" for u in elev2["units"]), "U41 read back from elevation")
    status, _, _ = ops.call("DELETE", f"/api/v1/devices/{dev['id']}")
    expect(status == 403, "ops has no delete permission", status)
    status, _, _ = admin.call("DELETE", f"/api/v1/devices/{dev['id']}")
    expect(status == 204, "admin removes the probe device", status)

    # platform objects: ops reads, only company-level admin changes
    status, _, _ = ops.call("POST", "/api/v1/idcs", {"name": "verify-idc", "code": "verify-idc"})
    expect(status == 403, "ops cannot create an IDC", status)

    # session: refresh rotates, reused refresh is refused
    s = new().login("ops")
    old = s.refresh_cookie()
    status, _, _ = s.call("POST", "/api/v1/auth/refresh")
    expect(status == 200 and s.refresh_cookie() != old, "refresh rotates the cookie", status)
    replay = new()
    status, _, _ = replay.call("POST", "/api/v1/auth/refresh", cookie=f"xcmdb_refresh={old}")
    expect(status == 401, "an already-used refresh token is refused", status)

    # error contract
    status, headers, _ = admin.call("GET", "/api/v1/no-such-endpoint")
    expect(status == 404 and headers.get("Content-Type", "").startswith("application/problem+json"), "unknown API path is problem+json", status)

    (ev / "api-summary.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    print(f"{len(RESULTS)} checks passed; evidence in {ev}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
