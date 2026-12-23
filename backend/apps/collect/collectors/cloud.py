"""跨雲：one `CloudProvider` interface, one adapter per cloud, one collector for all of them.

A provider only answers four questions for an account — regions, VPCs, instances, databases —
in one normalised shape. Adding GCP or Azure means writing one more adapter; the reconciler,
the API and the UI don't change. AWS runs against moto locally and in CI; 阿里雲 has no moto,
so it runs against `simulators/aliyun` (same official SDK, endpoint pointed at the simulator).
"""

from __future__ import annotations

from typing import Any, Protocol

from .base import CollectError, ConfigError, Credentials, Item, Progress, Snapshot, no_progress


class CloudProvider(Protocol):
    def account_id(self) -> str: ...
    def regions(self) -> list[dict[str, Any]]: ...  # {code, name}
    def vpcs(self, region: str) -> list[dict[str, Any]]: ...  # {vpc_id, name, cidr}
    def instances(self, region: str) -> list[dict[str, Any]]: ...  # see INSTANCE_FIELDS
    def databases(self, region: str) -> list[dict[str, Any]]: ...  # see DATABASE_FIELDS


#: The shape every adapter returns, so AWS and 阿里雲 land in the same columns.
INSTANCE_FIELDS = ("name", "instance_id", "instance_type", "ip", "public_ip", "state", "zone", "vpc_id")
DATABASE_FIELDS = ("name", "db_id", "engine", "engine_version", "db_class", "endpoint", "vpc_id")


class CloudCollector:
    provider_class: type

    def __init__(self, source, credentials: Credentials, progress: Progress = no_progress):
        self.source = source
        self.progress = progress
        self.provider: CloudProvider = self.provider_class(source, credentials)

    def collect(self) -> Snapshot:
        p = self.provider
        snap = Snapshot(meta={"account_id": p.account_id()})
        wanted = self.source.config.get("regions") or []
        regions = p.regions()
        if wanted:
            regions = [r for r in regions if r["code"] in wanted]
            missing = set(wanted) - {r["code"] for r in regions}
            if missing:
                raise ConfigError(f"帳號裡沒有這些 Region：{', '.join(sorted(missing))}")
        for i, region in enumerate(regions):
            code = region["code"]
            self.progress(10 + 80 * i // max(len(regions), 1), f"讀取 {code}")
            snap.items.append(Item("region", code, {"code": code, "name": region.get("name") or ""}))
            for v in p.vpcs(code):
                snap.items.append(Item("vpc", f"{code}/{v['vpc_id']}", v, parent=code))
            for inst in p.instances(code):
                tags = inst.pop("tags", {})
                snap.items.append(
                    Item("cloud_instance", f"{code}/{inst['instance_id']}", _pick(inst, INSTANCE_FIELDS), tags, code)
                )
            for db in p.databases(code):
                tags = db.pop("tags", {})
                snap.items.append(
                    Item("cloud_database", f"{code}/{db['db_id']}", _pick(db, DATABASE_FIELDS), tags, code)
                )
        return snap


def _pick(d: dict, names) -> dict:
    return {n: d.get(n) for n in names}


# ---------------------------------------------------------------------------------------------- AWS
class AwsProvider:
    """boto3. `source.endpoint` set → every client goes there (moto server); empty → real AWS."""

    GONE_STATES = {"terminated", "shutting-down"}

    def __init__(self, source, credentials: Credentials):
        import boto3
        from botocore.config import Config

        self.endpoint = source.endpoint or None
        if not (credentials.access_key_id and credentials.access_key_secret):
            # Never let boto3 fall back to the worker's own env / ~/.aws / instance role.
            raise ConfigError("沒有 AWS 憑證：請在來源設定憑證環境變數前綴，並在 worker 設好對應的環境變數")
        self.session = boto3.session.Session(
            aws_access_key_id=credentials.access_key_id or None,
            aws_secret_access_key=credentials.access_key_secret or None,
            region_name=source.config.get("home_region", "us-east-1"),  # for STS / DescribeRegions only
        )
        self.cfg = Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=10, read_timeout=30)

    def _client(self, service: str, region: str | None = None):
        return self.session.client(service, region_name=region, endpoint_url=self.endpoint, config=self.cfg)

    def _call(self, fn, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fn(**kwargs)
        except ClientError as exc:
            err = exc.response.get("Error", {})
            raise CollectError(f"AWS {err.get('Code', '')}: {err.get('Message', '')}") from exc
        except BotoCoreError as exc:
            raise CollectError(f"連不上 AWS：{exc}") from exc

    def _pages(self, client, op: str, key: str, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            for page in client.get_paginator(op).paginate(**kwargs):
                yield from page.get(key, [])
        except ClientError as exc:
            err = exc.response.get("Error", {})
            raise CollectError(f"AWS {err.get('Code', '')}: {err.get('Message', '')}") from exc
        except BotoCoreError as exc:
            raise CollectError(f"連不上 AWS：{exc}") from exc

    def account_id(self) -> str:
        return self._call(self._client("sts").get_caller_identity)["Account"]

    def regions(self):
        rows = self._call(self._client("ec2").describe_regions)["Regions"]
        return [{"code": r["RegionName"], "name": ""} for r in rows]

    def vpcs(self, region):
        out = []
        for v in self._pages(self._client("ec2", region), "describe_vpcs", "Vpcs"):
            tags = _aws_tags(v.get("Tags"))
            out.append({"vpc_id": v["VpcId"], "name": tags.get("Name", ""), "cidr": v.get("CidrBlock", "")})
        return out

    def instances(self, region):
        out = []
        for res in self._pages(self._client("ec2", region), "describe_instances", "Reservations"):
            for i in res.get("Instances", []):
                state = i.get("State", {}).get("Name", "")
                if state in self.GONE_STATES:
                    continue
                tags = _aws_tags(i.get("Tags"))
                out.append(
                    {
                        "name": tags.pop("Name", "") or i["InstanceId"],
                        "instance_id": i["InstanceId"],
                        "instance_type": i.get("InstanceType", ""),
                        "ip": i.get("PrivateIpAddress"),
                        "public_ip": i.get("PublicIpAddress"),
                        "state": state,
                        "zone": i.get("Placement", {}).get("AvailabilityZone", ""),
                        "vpc_id": i.get("VpcId"),
                        "tags": tags,
                    }
                )
        return out

    def databases(self, region):
        out = []
        for d in self._pages(self._client("rds", region), "describe_db_instances", "DBInstances"):
            if d.get("DBInstanceStatus") == "deleting":
                continue
            tags = _aws_tags(d.get("TagList"))
            out.append(
                {
                    "name": tags.pop("Name", "") or d["DBInstanceIdentifier"],
                    "db_id": d["DBInstanceIdentifier"],
                    "engine": d.get("Engine", ""),
                    "engine_version": d.get("EngineVersion", ""),
                    "db_class": d.get("DBInstanceClass", ""),
                    "endpoint": (d.get("Endpoint") or {}).get("Address", ""),
                    "vpc_id": (d.get("DBSubnetGroup") or {}).get("VpcId"),
                    "tags": tags,
                }
            )
        return out


def _aws_tags(tags) -> dict[str, str]:
    return {t["Key"]: t.get("Value", "") for t in (tags or [])}


class AwsCollector(CloudCollector):
    provider_class = AwsProvider


# -------------------------------------------------------------------------------------------- 阿里雲
class AliyunProvider:
    """Official SDKs (ECS, VPC, RDS). `source.endpoint` set → every product goes there over HTTP
    (the simulator); empty → each product's official regional endpoint over HTTPS."""

    PAGE = 100

    def __init__(self, source, credentials: Credentials):
        self.endpoint = source.endpoint or None
        self.credentials = credentials
        self._clients: dict[tuple[str, str], Any] = {}

    def _client(self, product: str, region: str):
        key = (product, region)
        if key in self._clients:
            return self._clients[key]
        from alibabacloud_tea_openapi.models import Config

        if product == "ecs":
            from alibabacloud_ecs20140526.client import Client
        elif product == "vpc":
            from alibabacloud_vpc20160428.client import Client
        else:
            from alibabacloud_rds20140815.client import Client
        cfg = Config(
            access_key_id=self.credentials.access_key_id or "missing",
            access_key_secret=self.credentials.access_key_secret or "missing",
            region_id=region,
            connect_timeout=10_000,
            read_timeout=30_000,
        )
        if self.endpoint:
            cfg.endpoint = self.endpoint.split("://")[-1]
            cfg.protocol = "https" if self.endpoint.startswith("https://") else "http"
        else:
            cfg.endpoint = f"{product}.{region}.aliyuncs.com" if product != "rds" else "rds.aliyuncs.com"
        self._clients[key] = Client(cfg)
        return self._clients[key]

    def _call(self, fn, request) -> dict:
        try:
            return fn(request).body.to_map()
        except Exception as exc:  # Tea raises TeaException / UnretryableException / socket errors
            code = getattr(exc, "code", "") or exc.__class__.__name__
            message = getattr(exc, "message", "") or str(exc)
            raise CollectError(f"阿里雲 {code}: {message}"[:500]) from exc

    def account_id(self) -> str:
        # The account id isn't returned by ECS/VPC/RDS; it is configured on the source (or STS in a later phase).
        return ""

    def regions(self):
        from alibabacloud_ecs20140526 import models as ecs

        body = self._call(self._client("ecs", "cn-hangzhou").describe_regions, ecs.DescribeRegionsRequest())
        return [{"code": r["RegionId"], "name": r.get("LocalName", "")} for r in body["Regions"]["Region"]]

    def vpcs(self, region):
        from alibabacloud_vpc20160428 import models as vpc

        out, page = [], 1
        while True:
            body = self._call(
                self._client("vpc", region).describe_vpcs,
                vpc.DescribeVpcsRequest(region_id=region, page_number=page, page_size=50),
            )
            rows = body.get("Vpcs", {}).get("Vpc", [])
            out += [{"vpc_id": v["VpcId"], "name": v.get("VpcName", ""), "cidr": v.get("CidrBlock", "")} for v in rows]
            if page * 50 >= body.get("TotalCount", 0) or not rows:
                return out
            page += 1

    def instances(self, region):
        from alibabacloud_ecs20140526 import models as ecs

        out, page = [], 1
        while True:
            body = self._call(
                self._client("ecs", region).describe_instances,
                ecs.DescribeInstancesRequest(region_id=region, page_number=page, page_size=self.PAGE),
            )
            rows = body.get("Instances", {}).get("Instance", [])
            for i in rows:
                vpc_attr = i.get("VpcAttributes") or {}
                private = (vpc_attr.get("PrivateIpAddress") or {}).get("IpAddress") or []
                public = (i.get("PublicIpAddress") or {}).get("IpAddress") or []
                eip = (i.get("EipAddress") or {}).get("IpAddress") or ""
                out.append(
                    {
                        "name": i.get("InstanceName") or i["InstanceId"],
                        "instance_id": i["InstanceId"],
                        "instance_type": i.get("InstanceType", ""),
                        "ip": private[0] if private else None,
                        "public_ip": (public[0] if public else eip) or None,
                        "state": (i.get("Status") or "").lower(),
                        "zone": i.get("ZoneId", ""),
                        "vpc_id": vpc_attr.get("VpcId") or None,
                        "tags": {t["TagKey"]: t.get("TagValue", "") for t in (i.get("Tags") or {}).get("Tag", [])},
                    }
                )
            if page * self.PAGE >= body.get("TotalCount", 0) or not rows:
                return out
            page += 1

    def databases(self, region):
        from alibabacloud_rds20140815 import models as rds

        client = self._client("rds", region)
        tags_by_db: dict[str, dict[str, str]] = {}
        body = self._call(client.describe_tags, rds.DescribeTagsRequest(region_id=region))
        for info in body.get("Items", {}).get("TagInfos", []):
            for db_id in (info.get("DBInstanceIds") or {}).get("DBInstanceIds", []):
                tags_by_db.setdefault(db_id, {})[info["TagKey"]] = info.get("TagValue", "")
        out, page = [], 1
        while True:
            body = self._call(
                client.describe_dbinstances,
                rds.DescribeDBInstancesRequest(region_id=region, page_number=page, page_size=self.PAGE),
            )
            rows = body.get("Items", {}).get("DBInstance", [])
            for d in rows:
                out.append(
                    {
                        "name": d.get("DBInstanceDescription") or d["DBInstanceId"],
                        "db_id": d["DBInstanceId"],
                        "engine": d.get("Engine", ""),
                        "engine_version": d.get("EngineVersion", ""),
                        "db_class": d.get("DBInstanceClass", ""),
                        "endpoint": d.get("ConnectionString", ""),
                        "vpc_id": d.get("VpcId") or None,
                        "tags": tags_by_db.get(d["DBInstanceId"], {}),
                    }
                )
            if page * self.PAGE >= body.get("TotalRecordCount", 0) or not rows:
                return out
            page += 1


class AliyunCollector(CloudCollector):
    provider_class = AliyunProvider
