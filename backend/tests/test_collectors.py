"""Collectors against simulators: AWS (moto, in-process), 阿里雲 (our simulator, in-process),
vCenter (vcsim) and iDRAC (Redfish Mockup Server) when their containers are reachable.

CI starts vcsim and the Redfish mockup as containers and sets VCSIM_ENDPOINT / REDFISH_ENDPOINT,
so nothing here needs a real account or key.
"""

import os
import socket
import threading
from types import SimpleNamespace

import pytest

from apps.collect.collectors.base import CollectError, Credentials
from apps.collect.collectors.cloud import DATABASE_FIELDS, INSTANCE_FIELDS, AliyunCollector, AwsCollector
from apps.collect.models import CollectSource, SourceKind
from apps.collect.reconcile import Reconciler
from apps.collect.sim.aliyun_server import serve
from apps.inventory.models import Resource

CREDS = Credentials(access_key_id="testing", access_key_secret="testing")


@pytest.fixture
def aliyun_sim():
    server = serve("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def moto_aws(monkeypatch):
    moto = pytest.importorskip("moto")
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    with moto.mock_aws():
        import boto3

        ec2 = boto3.client("ec2", region_name="ap-northeast-1")
        vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
        ec2.create_tags(Resources=[vpc], Tags=[{"Key": "Name", "Value": "tokyo-main"}])
        subnet = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
        image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]

        def launch(name, tags):
            t = [{"Key": "Name", "Value": name}] + [{"Key": k, "Value": v} for k, v in tags.items()]
            res = ec2.run_instances(
                ImageId=image,
                MinCount=1,
                MaxCount=1,
                InstanceType="t3.micro",
                SubnetId=subnet,
                TagSpecifications=[{"ResourceType": "instance", "Tags": t}],
            )
            return res["Instances"][0]["InstanceId"]

        ids = {
            "pay": launch("pay-api-tokyo-1", {"business": "pay", "service": "pay-api", "env": "prod"}),
            "plain": launch("plain-1", {}),
        }
        rds = boto3.client("rds", region_name="ap-northeast-1")
        rds.create_db_subnet_group(DBSubnetGroupName="main", DBSubnetGroupDescription="main", SubnetIds=[subnet])
        rds.create_db_instance(
            DBInstanceIdentifier="pay-db-1",
            DBInstanceClass="db.t3.micro",
            Engine="postgres",
            DBSubnetGroupName="main",
            MasterUsername="x",
            MasterUserPassword="not-a-secret-1",
            Tags=[{"Key": "business", "Value": "pay"}],
        )
        yield SimpleNamespace(ec2=ec2, ids=ids)


def _source(kind, endpoint="", **config):
    return SimpleNamespace(kind=kind, endpoint=endpoint, config={"regions": ["ap-northeast-1"], **config})


# ---------------------------------------------------------------------------- AWS
def test_aws_collector_reads_vpcs_instances_and_databases(moto_aws):
    snap = AwsCollector(_source(SourceKind.AWS), CREDS).collect()
    assert snap.meta["account_id"]
    names = {i.fields["name"]: i for i in snap.of("cloud_instance")}
    assert set(names) == {"pay-api-tokyo-1", "plain-1"}
    pay = names["pay-api-tokyo-1"]
    assert pay.tags == {"business": "pay", "service": "pay-api", "env": "prod"}, "Name tag becomes the name"
    assert pay.fields["vpc_id"] and pay.fields["ip"]
    assert [v.fields["name"] for v in snap.of("vpc") if v.fields["cidr"] == "10.0.0.0/16"] == ["tokyo-main"]
    (db,) = snap.of("cloud_database")
    assert db.fields["engine"] == "postgres" and db.tags == {"business": "pay"}


def test_terminated_aws_instance_is_gone_on_the_next_run(db, moto_aws, world):
    source = CollectSource.objects.create(name="aws", kind=SourceKind.AWS, config={"regions": ["ap-northeast-1"]})
    Reconciler(source).apply(AwsCollector(source, CREDS).collect())
    assert Resource.objects.filter(collected_by=source, gone_at=None).count() == 3
    moto_aws.ec2.terminate_instances(InstanceIds=[moto_aws.ids["plain"]])
    source.refresh_from_db()
    stats = Reconciler(source).apply(AwsCollector(source, CREDS).collect())
    assert stats["gone"] == 1
    assert Resource.objects.get(collected_by=source, external_id__endswith=moto_aws.ids["plain"]).gone_at is not None


def test_unknown_region_is_a_clear_error(moto_aws):
    with pytest.raises(CollectError, match="沒有這些 Region"):
        AwsCollector(_source(SourceKind.AWS, regions=["xx-nowhere-1"]), CREDS).collect()


# ---------------------------------------------------------------------------- 阿里雲
def test_aliyun_collector_reads_the_simulator_through_the_official_sdk(aliyun_sim):
    snap = AliyunCollector(_source(SourceKind.ALIYUN, aliyun_sim, regions=[]), CREDS).collect()
    assert {r.key for r in snap.of("region")} == {"cn-hongkong", "ap-southeast-1"}
    inst = {i.fields["name"]: i for i in snap.of("cloud_instance")}
    assert len(inst) == 10
    assert inst["pay-api-hk-01"].tags == {"business": "pay", "service": "pay-api", "env": "prod"}
    assert inst["pay-api-hk-01"].fields["public_ip"] == "47.75.0.10"
    assert inst["bastion-hk"].tags == {}
    dbs = {d.fields["db_id"]: d for d in snap.of("cloud_database")}
    assert dbs["rm-pay-hk-01"].tags["business"] == "pay" and dbs["rm-misc-hk-01"].tags == {}


def test_aliyun_bad_region_raises_collect_error(aliyun_sim):
    with pytest.raises(CollectError):
        AliyunCollector(_source(SourceKind.ALIYUN, aliyun_sim, regions=["cn-nowhere"]), CREDS).collect()


def test_aliyun_unreachable_endpoint_raises_collect_error():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(CollectError):
        AliyunCollector(_source(SourceKind.ALIYUN, f"http://127.0.0.1:{port}", regions=[]), CREDS).collect()


# ---------------------------------------------------------------------------- 跨雲：same fields
def test_aws_and_aliyun_land_in_the_same_fields(moto_aws, aliyun_sim):
    aws = AwsCollector(_source(SourceKind.AWS), CREDS).collect()
    ali = AliyunCollector(_source(SourceKind.ALIYUN, aliyun_sim, regions=[]), CREDS).collect()
    for snap in (aws, ali):
        assert all(set(i.fields) == set(INSTANCE_FIELDS) for i in snap.of("cloud_instance"))
        assert all(set(d.fields) == set(DATABASE_FIELDS) for d in snap.of("cloud_database"))


def test_aws_and_aliyun_show_up_in_one_resource_list(db, world, api, moto_aws, aliyun_sim):
    aws = CollectSource.objects.create(name="aws", kind=SourceKind.AWS, config={"regions": ["ap-northeast-1"]})
    ali = CollectSource.objects.create(
        name="ali", kind=SourceKind.ALIYUN, endpoint=aliyun_sim, config={"account_id": "sim-1"}
    )
    Reconciler(aws).apply(AwsCollector(aws, CREDS).collect())
    Reconciler(ali).apply(AliyunCollector(ali, CREDS).collect())
    res = api(world.users.admin).get("/api/v1/cloud-instances?page_size=100&ordering=name").json()["results"]
    collected = [r for r in res if r["name"] in {"pay-api-tokyo-1", "pay-api-hk-01"}]
    assert {r["provider"] for r in collected} == {"aws", "aliyun"}
    assert len({tuple(sorted(r)) for r in collected}) == 1, "same columns for both clouds"
    assert all(r["node"] == world.pay_prod.pk for r in collected), "both auto-attributed by business tags"


# ---------------------------------------------------------------------------- vCenter / Redfish (containers)
def _reachable(endpoint):
    if not endpoint:
        return False
    host, _, port = endpoint.split("://")[-1].partition(":")
    try:
        with socket.create_connection((host, int(port or 443)), timeout=1):
            return True
    except OSError:
        return False


VCSIM = os.environ.get("VCSIM_ENDPOINT", "localhost:8989")
REDFISH = os.environ.get("REDFISH_ENDPOINT", "http://localhost:8000")
needs_vcsim = pytest.mark.skipif(not _reachable(VCSIM), reason="vcsim not running (CI starts it)")
needs_redfish = pytest.mark.skipif(not _reachable(REDFISH), reason="Redfish mockup not running (CI starts it)")


@needs_vcsim
def test_vsphere_collector_against_vcsim():
    from apps.collect.collectors.vsphere import VSphereCollector

    src = SimpleNamespace(kind=SourceKind.VCENTER, endpoint=VCSIM, config={"verify_tls": False})
    snap = VSphereCollector(src, Credentials(username="user", password="pass")).collect()
    counts = snap.counts()
    assert counts["cluster"] >= 1 and counts["hypervisor"] >= 1 and counts["vm"] >= 1
    vm = snap.of("vm")[0]
    assert vm.fields["power_state"] in {"on", "off", "suspended"} and vm.parent
    hosts = {h.key for h in snap.of("hypervisor")}
    assert all(v.parent in hosts for v in snap.of("vm"))


@needs_vcsim
def test_vsphere_wrong_port_is_a_collect_error():
    from apps.collect.collectors.vsphere import VSphereCollector

    host = VCSIM.split(":")[0]
    src = SimpleNamespace(kind=SourceKind.VCENTER, endpoint=f"{host}:1", config={"verify_tls": False, "timeout": 2})
    with pytest.raises(CollectError, match="連不上 vCenter"):
        VSphereCollector(src, Credentials()).collect()


@needs_redfish
def test_redfish_collector_against_dmtf_mockup():
    from apps.collect.collectors.redfish import RedfishCollector

    src = SimpleNamespace(kind=SourceKind.REDFISH, endpoint=REDFISH, config={})
    snap = RedfishCollector(src, Credentials()).collect()
    (server,) = snap.of("server")
    assert server.key == server.fields["sn"]
    assert server.fields["manufacturer"] and server.fields["model"]
