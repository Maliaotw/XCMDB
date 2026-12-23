"""模擬阿里雲：just enough of ECS / VPC / RDS OpenAPI for the official SDK to talk to.

Aliyun has no moto. This answers DescribeRegions, DescribeInstances, DescribeVpcs,
DescribeDBInstances and DescribeTags in the documented response shapes, ignores signatures,
and keeps state in memory. The real `AliyunProvider` (official SDK) points its endpoint here, so
locally and in tests the adapter code that would talk to Aliyun is the code that runs.

    python -m apps.collect.sim.aliyun_server --port 9000

Test helpers (not part of Aliyun's API):
    GET  /_sim/state                         whole state as JSON
    POST /_sim/reset                         back to the built-in demo data
    POST /_sim/instances                     body: one instance (InstanceId, RegionId, ... ) to add
    POST /_sim/instances/<id>/delete         remove an instance (it is "released")
    POST /_sim/instances/<id>/stop           Status → Stopped

Standard library only, so it also runs in-process inside tests.
"""

from __future__ import annotations

import argparse
import copy
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

REGIONS = [
    {"RegionId": "cn-hongkong", "LocalName": "中國香港", "RegionEndpoint": "ecs.cn-hongkong.aliyuncs.com"},
    {"RegionId": "ap-southeast-1", "LocalName": "新加坡", "RegionEndpoint": "ecs.ap-southeast-1.aliyuncs.com"},
]

# (name, region, business, service, env, type) — tags follow the CMDB convention; some have none on purpose.
_INSTANCES = [
    ("pay-api-hk-01", "cn-hongkong", "pay", "pay-api", "prod", "ecs.g7.large"),
    ("pay-api-hk-02", "cn-hongkong", "pay", "pay-api", "prod", "ecs.g7.large"),
    ("risk-hk-01", "cn-hongkong", "pay", "risk", "prod", "ecs.c7.xlarge"),
    ("member-sg-01", "ap-southeast-1", "member", "member-api", "prod", "ecs.g7.large"),
    ("member-sg-stg-01", "ap-southeast-1", "member", "member-api", "staging", "ecs.g7.large"),
    ("content-sg-01", "ap-southeast-1", "content", "content-api", "prod", "ecs.c7.xlarge"),
    ("reco-sg-01", "ap-southeast-1", "content", "reco", "prod", "ecs.c7.xlarge"),
    ("dwh-hk-01", "cn-hongkong", "data", "dwh", "prod", "ecs.r7.2xlarge"),
    ("bastion-hk", "cn-hongkong", None, None, None, "ecs.t6-c1m2.large"),
    ("tmp-test-sg", "ap-southeast-1", None, None, None, "ecs.t6-c1m2.large"),
]
_DATABASES = [
    ("rm-pay-hk-01", "cn-hongkong", "支付主庫", "MySQL", "8.0", "pay", "pay-api", "prod"),
    ("pgm-member-sg-01", "ap-southeast-1", "會員庫", "PostgreSQL", "16.0", "member", "member-api", "prod"),
    ("rm-misc-hk-01", "cn-hongkong", "雜項庫", "MySQL", "8.0", None, None, None),
]


def _vpc_id(region: str) -> str:
    return f"vpc-sim{region.replace('-', '')[:12]}"


def initial_state() -> dict:
    vpcs = {
        r["RegionId"]: [
            {
                "VpcId": _vpc_id(r["RegionId"]),
                "VpcName": f"{r['LocalName']}-main",
                "CidrBlock": f"192.168.{i * 16}.0/20",
                "RegionId": r["RegionId"],
                "Status": "Available",
            }
        ]
        for i, r in enumerate(REGIONS)
    }
    instances = []
    for i, (name, region, business, service, env, itype) in enumerate(_INSTANCES):
        tags = []
        if business:
            tags = [
                {"TagKey": "business", "TagValue": business},
                {"TagKey": "service", "TagValue": service},
                {"TagKey": "env", "TagValue": env},
            ]
        instances.append(
            {
                "InstanceId": f"i-sim{i:017d}",
                "InstanceName": name,
                "InstanceType": itype,
                "RegionId": region,
                "ZoneId": f"{region}-b",
                "Status": "Running",
                "VpcAttributes": {
                    "VpcId": _vpc_id(region),
                    "PrivateIpAddress": {"IpAddress": [f"192.168.{(0 if region == 'cn-hongkong' else 16)}.{10 + i}"]},
                },
                "PublicIpAddress": {"IpAddress": [f"47.75.0.{10 + i}"] if i % 3 == 0 else []},
                "EipAddress": {"IpAddress": ""},
                "Tags": {"Tag": tags},
            }
        )
    databases = []
    for db_id, region, desc, engine, version, business, service, env in _DATABASES:
        databases.append(
            {
                "DBInstanceId": db_id,
                "DBInstanceDescription": desc,
                "Engine": engine,
                "EngineVersion": version,
                "DBInstanceClass": "mysql.n2.medium.1" if engine == "MySQL" else "pg.n2.medium.1",
                "RegionId": region,
                "VpcId": _vpc_id(region),
                "ConnectionString": f"{db_id}.{engine.lower()}.rds.aliyuncs.com",
                "DBInstanceStatus": "Running",
                "_tags": {"business": business, "service": service, "env": env} if business else {},
            }
        )
    return {"vpcs": vpcs, "instances": instances, "databases": databases}


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = initial_state()

    def reset(self):
        with self.lock:
            self.data = initial_state()


def _page(rows: list, params: dict, size_key="PageSize", default=10, max_size=100):
    number = max(int(params.get("PageNumber", 1) or 1), 1)
    size = min(max(int(params.get(size_key, default) or default), 1), max_size)
    return rows[(number - 1) * size : number * size], number, size


def handle_action(state: State, action: str, params: dict) -> tuple[int, dict]:
    request_id = str(uuid.uuid4()).upper()
    region = params.get("RegionId", "")
    d = state.data
    if action == "DescribeRegions":
        return 200, {"RequestId": request_id, "Regions": {"Region": REGIONS}}
    if action in ("DescribeInstances", "DescribeVpcs", "DescribeDBInstances", "DescribeTags") and region not in {
        r["RegionId"] for r in REGIONS
    }:
        return 400, {"RequestId": request_id, "Code": "InvalidRegionId.NotFound", "Message": f"{region} not found"}
    if action == "DescribeInstances":
        rows = [i for i in d["instances"] if i["RegionId"] == region]
        page, number, size = _page(rows, params)
        return 200, {
            "RequestId": request_id,
            "TotalCount": len(rows),
            "PageNumber": number,
            "PageSize": size,
            "Instances": {"Instance": page},
        }
    if action == "DescribeVpcs":
        rows = d["vpcs"].get(region, [])
        page, number, size = _page(rows, params, max_size=50)
        return 200, {
            "RequestId": request_id,
            "TotalCount": len(rows),
            "PageNumber": number,
            "PageSize": size,
            "Vpcs": {"Vpc": page},
        }
    if action == "DescribeDBInstances":
        rows = [
            {k: v for k, v in x.items() if not k.startswith("_")} for x in d["databases"] if x["RegionId"] == region
        ]
        page, number, size = _page(rows, params, default=30)
        return 200, {
            "RequestId": request_id,
            "TotalRecordCount": len(rows),
            "PageNumber": number,
            "PageRecordCount": len(page),
            "Items": {"DBInstance": page},
        }
    if action == "DescribeTags":
        by_tag: dict[tuple[str, str], list[str]] = {}
        for x in d["databases"]:
            if x["RegionId"] != region:
                continue
            for k, v in x["_tags"].items():
                by_tag.setdefault((k, v), []).append(x["DBInstanceId"])
        infos = [
            {"TagKey": k, "TagValue": v, "DBInstanceIds": {"DBInstanceIds": ids}}
            for (k, v), ids in sorted(by_tag.items())
        ]
        return 200, {"RequestId": request_id, "Items": {"TagInfos": infos}}
    return 400, {
        "RequestId": request_id,
        "Code": "InvalidAction.NotFound",
        "Message": f"Specified api {action} is not found",
    }


def handle_sim(state: State, method: str, path: str, body: dict) -> tuple[int, dict]:
    parts = [p for p in path.split("/") if p][1:]  # drop "_sim"
    if method == "GET" and parts == ["state"]:
        return 200, state.data
    if method == "POST" and parts == ["reset"]:
        state.reset()
        return 200, {"ok": True}
    with state.lock:
        instances = state.data["instances"]
        if method == "POST" and parts == ["instances"]:
            inst = copy.deepcopy(body)
            inst.setdefault("InstanceId", f"i-sim{uuid.uuid4().hex[:17]}")
            inst.setdefault("Status", "Running")
            inst.setdefault("ZoneId", f"{inst['RegionId']}-b")
            inst.setdefault(
                "VpcAttributes", {"VpcId": _vpc_id(inst["RegionId"]), "PrivateIpAddress": {"IpAddress": []}}
            )
            inst.setdefault("PublicIpAddress", {"IpAddress": []})
            inst.setdefault("Tags", {"Tag": []})
            instances.append(inst)
            return 200, inst
        if method == "POST" and len(parts) == 3 and parts[0] == "instances":
            target = next((i for i in instances if i["InstanceId"] == parts[1]), None)
            if target is None:
                return 404, {"error": "no such instance"}
            if parts[2] == "delete":
                instances.remove(target)
                return 200, {"ok": True}
            if parts[2] == "stop":
                target["Status"] = "Stopped"
                return 200, target
    return 404, {"error": "unknown sim endpoint"}


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json;charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _handle(self):
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode() if length else ""
            if url.path.startswith("/_sim"):
                try:
                    body = json.loads(raw) if raw else {}
                except ValueError:
                    return self._send(400, {"error": "body is not JSON"})
                return self._send(*handle_sim(state, self.command, url.path, body))
            params = {k: v[0] for k, v in parse_qs(url.query).items()}
            if raw and "x-www-form-urlencoded" in (self.headers.get("Content-Type") or ""):
                params.update({k: v[0] for k, v in parse_qs(raw).items()})
            action = self.headers.get("x-acs-action") or params.get("Action", "")
            if url.path == "/healthz":
                return self._send(200, {"ok": True})
            self._send(*handle_action(state, action, params))

        do_GET = do_POST = _handle

        def log_message(self, *_args):
            pass

    return Handler


def serve(host: str = "0.0.0.0", port: int = 9000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(State()))


def main():
    parser = argparse.ArgumentParser(description="模擬阿里雲 ECS / VPC / RDS")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9000)
    args = parser.parse_args()
    server = serve(args.host, args.port)
    print(f"aliyun simulator on {args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
