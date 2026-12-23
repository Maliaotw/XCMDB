"""拓樸圖（第五期）：四種視圖都依範圍過濾；範圍外的鄰居只是「範圍外的設備」."""

import json

import pytest

from apps.assets.models import Device, DeviceKind
from apps.topology import graph
from apps.topology.models import Link

pytestmark = pytest.mark.django_db


@pytest.fixture
def net(world):
    """core (未歸屬) → tor (未歸屬) → pay-srv, member-srv."""
    core = Device.objects.create(name="sw-core-01", sn="SN-core", device_kind=DeviceKind.NETWORK, node=None)
    tor = Device.objects.create(name="sw-tor-01", sn="SN-tor", device_kind=DeviceKind.NETWORK, node=None, ip="10.0.0.1")
    Link.objects.create(a=core, a_port="Eth1/1", b=tor, b_port="Eth1/49")
    Link.objects.create(a=tor, a_port="Eth1/1", b=world.pay_srv, b_port="eth0")
    Link.objects.create(a=tor, a_port="Eth1/2", b=world.member_srv, b_port="eth0")
    return {"core": core, "tor": tor}


def topo(api, user, view, **params):
    resp = api(user).get(f"/api/v1/topology/{view}", params)
    assert resp.status_code == 200, resp.content
    return resp.json()


def labels(data):
    return {n["label"] for n in data["nodes"]}


def test_network_view_masks_neighbours_outside_the_scope(world, api, net):
    data = topo(api, world.users.ops_pay, "network")
    assert "pay-srv" in labels(data)
    assert {"member-srv", "sw-tor-01", "sw-core-01"}.isdisjoint(labels(data))
    masked = [n for n in data["nodes"] if n["type"] == "masked"]
    assert len(masked) == 1 and masked[0]["resource_id"] is None and masked[0]["sublabel"] == ""
    raw = json.dumps(data)
    for leak in ("sw-tor", "10.0.0.1", "Eth1/1", str(net["tor"].pk) + '"'):
        assert leak not in raw
    edge = data["edges"][0]
    assert edge["label"] == "? ↔ eth0"


def test_network_view_walks_up_not_down(world, api, net):
    data = topo(api, world.users.admin, "network", node=world.pay.pk)
    assert {"pay-srv", "sw-tor-01", "sw-core-01"} <= labels(data)
    assert "member-srv" not in labels(data)  # same ToR, other line: not part of 支付's picture
    full = topo(api, world.users.admin, "network")
    assert {"pay-srv", "member-srv", "sw-tor-01", "sw-core-01"} <= labels(full)
    edges = {(e["source"], e["target"]) for e in full["edges"]}
    assert (f"res:{net['core'].pk}", f"res:{net['tor'].pk}") in edges  # upstream → downstream


def test_virtualization_view_is_scoped(world, api):
    data = topo(api, world.users.ops_pay, "virtualization")
    assert {"vc", "c1", "esxi-1.example", "pay-vm"} <= labels(data)
    assert "member-vm" not in labels(data)
    hv = next(n for n in data["nodes"] if n["type"] == "hypervisor")
    # The ESXi's server is in member/staging: ops on 支付 can't open it.
    assert hv["resource_id"] is None and hv["managed_state"] is None
    mine = topo(api, world.users.ops_member_stg, "virtualization")
    hv = next(n for n in mine["nodes"] if n["type"] == "hypervisor")
    assert hv["resource_id"] == world.esxi.pk


def test_business_view_is_scoped(world, api):
    data = topo(api, world.users.ops_pay, "business")
    raw = json.dumps(data, ensure_ascii=False)
    assert {"Pay", "PayAPI", "pay-srv", "pay-vm", "pay-ec2", "pay-db"} <= labels(data)
    for leak in ("Member", "member-", "orphan-srv", "未歸屬"):
        assert leak not in raw
    # pay-vm runs on esxi-1 in rack A01; the rack is a platform object everyone may see.
    assert {"esxi-1.example", "IDC-1 A01"} <= labels(data)
    admin = topo(api, world.users.admin, "business")
    assert {"未歸屬", "orphan-srv", "member-vm"} <= labels(admin)


def test_cloud_view_is_scoped(world, api):
    data = topo(api, world.users.ops_pay, "cloud")
    assert {"pay-ec2", "pay-db", "ap-northeast-1"} <= labels(data)
    assert {"member-ec2", "member-db"}.isdisjoint(labels(data))


def test_counts_and_resource_links(world, api):
    world.pay_vm.managed_state = "managed"
    world.pay_vm.save()
    data = topo(api, world.users.ops_pay, "business")
    node = next(n for n in data["nodes"] if n["label"] == "pay-vm")
    assert node["resource_id"] == world.pay_vm.pk and node["managed_state"] == "managed"
    assert data["managed_counts"]["managed"] == 1


def test_filters_and_errors(world, api):
    assert api(world.users.nobody).get("/api/v1/topology/business").status_code == 403
    assert api(world.users.admin).get("/api/v1/topology/nope").status_code == 404
    # A node outside your scope is a node that doesn't exist.
    assert api(world.users.ops_pay).get("/api/v1/topology/business", {"node": world.member.pk}).status_code == 404
    assert api(world.users.ops_pay).get("/api/v1/topology/business", {"node": "x"}).status_code == 400
    assert api().get("/api/v1/topology/business").status_code == 401


def test_big_graphs_are_truncated(world, api, monkeypatch):
    monkeypatch.setattr(graph, "MAX_NODES", 5)
    data = topo(api, world.users.admin, "business")
    assert data["truncated"] is True and len(data["nodes"]) == 5
    ids = {n["id"] for n in data["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in data["edges"])


def test_links_enforce_one_cable_per_port(world, net):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        Link.objects.create(a=net["tor"], a_port="Eth1/1", b=world.orphan_srv, b_port="eth0")
    with pytest.raises(IntegrityError), transaction.atomic():
        Link.objects.create(a=world.pay_srv, a_port="x", b=world.pay_srv, b_port="y")


@pytest.fixture
def member_owned(world):
    """A vCenter and a cloud account that 會員's own collect source brought in, with 支付 resources on them."""
    from apps.cloud.models import VPC, CloudAccount, CloudInstance, CloudRegion, Provider
    from apps.collect.models import CollectSource, SourceKind
    from apps.virtualization.models import Cluster, Hypervisor, VCenter, VirtualMachine

    vc = VCenter.objects.create(name="member-vc-secret", host="x")
    cl = Cluster.objects.create(vcenter=vc, name="member-cluster-secret")
    hv = Hypervisor.objects.create(cluster=cl, name="member-esxi-secret", ip="10.9.9.9")
    VirtualMachine.objects.create(name="pay-vm-on-member-vc", uuid="u-9", hypervisor=hv, node=world.pay_prod)
    acct = CloudAccount.objects.create(provider=Provider.AWS, name="member-aws-secret", account_id="9")
    region = CloudRegion.objects.create(account=acct, code="us-west-2")
    vpc = VPC.objects.create(region=region, vpc_id="vpc-9", name="member-vpc-secret", cidr="10.9.0.0/16")
    CloudInstance.objects.create(
        region=region,
        vpc=vpc,
        name="pay-ec2-on-member-acct",
        instance_id="i-9",
        instance_type="t3",
        node=world.pay_prod,
    )
    CollectSource.objects.create(name="member-vc", kind=SourceKind.VCENTER, node=world.member, vcenter=vc)
    CollectSource.objects.create(name="member-aws", kind=SourceKind.AWS, node=world.member, cloud_account=acct)


@pytest.mark.parametrize("view", ["business", "virtualization", "cloud"])
def test_another_lines_platform_stays_hidden_but_your_resources_on_it_stay(world, api, member_owned, view):
    """Review: the business view printed the hidden ESXi's name and IP; the other two dropped your hosts."""
    data = topo(api, world.users.ops_pay, view)
    raw = json.dumps(data, ensure_ascii=False)
    for leak in (
        "member-esxi-secret",
        "10.9.9.9",
        "member-aws-secret",
        "member-vpc-secret",
        "member-cluster-secret",
        "member-vc-secret",
    ):
        assert leak not in raw
    mine = {"business": {"pay-vm-on-member-vc", "pay-ec2-on-member-acct"}, "virtualization": {"pay-vm-on-member-vc"}}
    assert mine.get(view, {"pay-ec2-on-member-acct"}) <= labels(data)
    assert any(n["type"] == "masked" for n in data["nodes"])
    everything = json.dumps(topo(api, world.users.admin, "business"), ensure_ascii=False)
    assert "member-esxi-secret" in everything and "member-aws-secret" in everything


def test_racks_need_idc_view(world, api):
    from apps.rbac.models import Permission, Role, RoleBinding

    role = Role.objects.create(code="res-only", name="resources only")
    role.permissions.set(Permission.objects.filter(code__in=["resource.view", "business.view"]))
    RoleBinding.objects.create(user=world.users.nobody, role=role, node=world.root)
    data = topo(api, world.users.nobody, "business")
    assert "IDC-1 A01" not in labels(data)
    assert "機櫃" in labels(data)
