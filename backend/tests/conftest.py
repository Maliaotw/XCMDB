from types import SimpleNamespace

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.assets.models import IDC, Device, DeviceKind, Rack
from apps.cloud.models import CloudAccount, CloudDatabase, CloudInstance, CloudRegion, Provider
from apps.org.models import BusinessNode, NodeKind
from apps.rbac.models import Role, RoleBinding
from apps.rbac.services import sync_registry
from apps.virtualization.models import Cluster, Hypervisor, VCenter, VirtualMachine

PASSWORD = "test-pass-123"


def node(name, kind, parent=None, code=None):
    return BusinessNode.objects.create(name=name, code=code or name.lower(), kind=kind, parent=parent)


def bind(user, role_code, n):
    RoleBinding.objects.create(user=user, role=Role.objects.get(code=role_code), node=n)
    return user


@pytest.fixture
def world(db):
    """Small company: two lines (pay, member), one env each side, a few resources of every kind."""
    sync_registry()
    root = node("Company", NodeKind.COMPANY, code="co")
    pay = node("Pay", NodeKind.LINE, root)
    pay_api = node("PayAPI", NodeKind.SERVICE, pay, code="pay-api")
    pay_prod = node("prod", NodeKind.ENV, pay_api)
    pay_stg = node("staging", NodeKind.ENV, pay_api)
    member = node("Member", NodeKind.LINE, root)
    member_api = node("MemberAPI", NodeKind.SERVICE, member, code="member-api")
    member_prod = node("prod", NodeKind.ENV, member_api)
    member_stg = node("staging", NodeKind.ENV, member_api)

    idc = IDC.objects.create(name="IDC-1", code="idc1")
    rack = Rack.objects.create(idc=idc, name="A01", height=42)

    def device(name, n, u=None, h=1, kind=DeviceKind.SERVER):
        return Device.objects.create(
            name=name, sn=f"SN-{name}", device_kind=kind, node=n, rack=rack if u else None, u_start=u, u_height=h
        )

    pay_srv = device("pay-srv", pay_prod, u=1, h=2)
    member_srv = device("member-srv", member_prod, u=5)
    orphan_srv = device("orphan-srv", None, u=10)
    esxi = device("esxi-1", member_stg, u=20, h=2)

    vc = VCenter.objects.create(name="vc", host="vc.example")
    cl = Cluster.objects.create(vcenter=vc, name="c1")
    hv = Hypervisor.objects.create(cluster=cl, device=esxi, name="esxi-1.example")
    pay_vm = VirtualMachine.objects.create(name="pay-vm", uuid="u-1", hypervisor=hv, node=pay_stg)
    member_vm = VirtualMachine.objects.create(name="member-vm", uuid="u-2", hypervisor=hv, node=member_prod)

    acct = CloudAccount.objects.create(provider=Provider.AWS, name="aws", account_id="1")
    region = CloudRegion.objects.create(account=acct, code="ap-northeast-1")
    pay_ec2 = CloudInstance.objects.create(
        region=region, name="pay-ec2", instance_id="i-1", instance_type="t3", node=pay_prod
    )
    member_ec2 = CloudInstance.objects.create(
        region=region, name="member-ec2", instance_id="i-2", instance_type="t3", node=member_prod
    )
    pay_db = CloudDatabase.objects.create(
        region=region, name="pay-db", db_id="db-1", engine="mysql", db_class="x", node=pay_prod
    )
    member_db = CloudDatabase.objects.create(
        region=region, name="member-db", db_id="db-2", engine="mysql", db_class="x", node=member_prod
    )

    def user(username):
        return User.objects.create_user(username=username, password=PASSWORD)

    users = SimpleNamespace(
        admin=bind(user("admin"), "admin", root),
        viewer=bind(user("viewer"), "viewer", root),
        ops_pay=bind(user("ops_pay"), "ops", pay),
        ops_member_stg=bind(user("ops_member_stg"), "ops", member_stg),
        nobody=user("nobody"),
    )
    return SimpleNamespace(
        root=root,
        pay=pay,
        pay_api=pay_api,
        pay_prod=pay_prod,
        pay_stg=pay_stg,
        member=member,
        member_api=member_api,
        member_prod=member_prod,
        member_stg=member_stg,
        idc=idc,
        rack=rack,
        vc=vc,
        cluster=cl,
        hv=hv,
        region=region,
        pay_srv=pay_srv,
        member_srv=member_srv,
        orphan_srv=orphan_srv,
        esxi=esxi,
        pay_vm=pay_vm,
        member_vm=member_vm,
        pay_ec2=pay_ec2,
        member_ec2=member_ec2,
        pay_db=pay_db,
        member_db=member_db,
        users=users,
    )


@pytest.fixture
def api():
    def make(user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return make
