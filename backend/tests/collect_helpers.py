"""Builders for hand-written snapshots, so reconcile rules are tested without any upstream."""

from apps.collect.collectors.base import Item, Snapshot
from apps.collect.models import CollectSource, SourceKind


def aws_source(name="aws-test", **kw):
    return CollectSource.objects.create(name=name, kind=SourceKind.AWS, endpoint="http://moto:5000", **kw)


def vc_source(name="vc-test"):
    return CollectSource.objects.create(name=name, kind=SourceKind.VCENTER, endpoint="vcsim:8989")


def cloud_snapshot(instances, databases=(), account="999", region="ap-northeast-1"):
    """instances: [(instance_id, name, tags, extra fields)]"""
    snap = Snapshot(meta={"account_id": account})
    snap.items.append(Item("region", region, {"code": region, "name": "東京"}))
    snap.items.append(
        Item("vpc", f"{region}/vpc-1", {"vpc_id": "vpc-1", "name": "main", "cidr": "10.0.0.0/16"}, parent=region)
    )
    for iid, name, tags, *extra in instances:
        fields = {
            "name": name,
            "instance_id": iid,
            "instance_type": "t3.micro",
            "ip": "10.0.0.10",
            "public_ip": None,
            "state": "running",
            "zone": f"{region}a",
            "vpc_id": "vpc-1",
        } | (extra[0] if extra else {})
        snap.items.append(Item("cloud_instance", f"{region}/{iid}", fields, dict(tags), region))
    for db_id, name, tags in databases:
        fields = {
            "name": name,
            "db_id": db_id,
            "engine": "postgres",
            "engine_version": "16",
            "db_class": "db.t3.micro",
            "endpoint": f"{db_id}.example",
            "vpc_id": "vpc-1",
        }
        snap.items.append(Item("cloud_database", f"{region}/{db_id}", fields, dict(tags), region))
    return snap


def vc_snapshot(vms, version="8.0.3"):
    """vms: [(uuid, name, tags, extra fields)]"""
    snap = Snapshot(meta={"instance_uuid": "vc-uuid", "version": version})
    snap.items.append(Item("cluster", "domain-c1", {"name": "C1"}))
    snap.items.append(
        Item(
            "hypervisor",
            "host-1",
            {"name": "esx-sim-1", "version": "8.0.2", "cpu_cores": 8, "memory_gb": 64},
            parent="domain-c1",
        )
    )
    for uuid, name, tags, *extra in vms:
        fields = {
            "name": name,
            "uuid": uuid,
            "ip": "10.1.0.5",
            "os": "Ubuntu",
            "cpu": 2,
            "memory_gb": 4,
            "disk_gb": 40,
            "power_state": "on",
        } | (extra[0] if extra else {})
        snap.items.append(Item("vm", uuid, fields, dict(tags), parent="host-1"))
    return snap


PAY_TAGS = {"business": "pay", "service": "pay-api", "env": "prod"}
