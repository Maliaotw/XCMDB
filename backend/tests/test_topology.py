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
