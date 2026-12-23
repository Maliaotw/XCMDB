import pytest
from django.contrib.auth.models import Group

from apps.rbac import services
from apps.rbac.models import Role, RoleBinding

pytestmark = pytest.mark.django_db


def test_me_permissions_lists_codes_and_scope(world, api):
    data = api(world.users.ops_pay).get("/api/v1/me/permissions").json()
    assert "resource.change" in data["codes"] and "rbac.change" not in data["codes"]
    assert data["scopes"]["resource.view"] == {"everything": False, "node_ids": [world.pay.pk]}


def test_root_binding_means_everything(world):
    assert services.scope_for(world.users.viewer, "resource.view").everything


def test_nested_bindings_collapse_to_the_widest(world):
    RoleBinding.objects.create(user=world.users.ops_pay, role=Role.objects.get(code="ops"), node=world.pay_prod)
    world.users.ops_pay.__dict__.pop("_xcmdb_grants", None)
    assert services.scope_for(world.users.ops_pay, "resource.view").paths == (world.pay.path,)


def test_group_bindings_apply(world):
    group = Group.objects.create(name="member-team")
    world.users.nobody.groups.add(group)
    RoleBinding.objects.create(group=group, role=Role.objects.get(code="viewer"), node=world.member)
    assert services.has_on_node(world.users.nobody, "resource.view", world.member_prod)
    assert not services.has_on_node(world.users.nobody, "resource.view", world.pay_prod)


def test_superuser_bypasses_scope(world, django_user_model):
    su = django_user_model.objects.create_superuser("root", password="x")
    assert services.has_on_node(su, "rbac.change", None)


def test_ops_cannot_grant_roles(world, api):
    res = api(world.users.ops_pay).post(
        "/api/v1/role-bindings",
        {"user": world.users.nobody.pk, "role": Role.objects.get(code="viewer").pk, "node": world.pay.pk},
    )
    assert res.status_code == 403


def test_admin_can_grant_and_new_binding_takes_effect(world, api):
    res = api(world.users.admin).post(
        "/api/v1/role-bindings",
        {"user": world.users.nobody.pk, "role": Role.objects.get(code="viewer").pk, "node": world.member.pk},
    )
    assert res.status_code == 201, res.json()
    got = api(world.users.nobody).get("/api/v1/resources?page_size=100").json()["results"]
    assert {r["name"] for r in got} == {"member-srv", "member-vm", "member-ec2", "member-db", "esxi-1"}


def test_no_privilege_escalation_when_granting(world, api):
    """A line-level admin cannot hand out a role containing codes it doesn't hold there."""
    line_admin_role = Role.objects.create(code="line-admin", name="業務線管理員")
    line_admin_role.permissions.set(Role.objects.get(code="viewer").permissions.all())
    line_admin_role.permissions.add(*Role.objects.get(code="admin").permissions.filter(code="rbac.change"))
    RoleBinding.objects.create(user=world.users.nobody, role=line_admin_role, node=world.pay)

    res = api(world.users.nobody).post(
        "/api/v1/role-bindings",
        {"user": world.users.ops_member_stg.pk, "role": Role.objects.get(code="admin").pk, "node": world.pay.pk},
    )
    assert res.status_code == 403
    assert "resource.change" in res.json()["detail"]


def test_binding_needs_exactly_one_subject(world, api):
    res = api(world.users.admin).post(
        "/api/v1/role-bindings", {"role": Role.objects.get(code="viewer").pk, "node": world.pay.pk}
    )
    assert res.status_code == 400
