"""權限管理介面的 API (第三期)：自訂角色、授權、有效權限."""

import pytest

from apps.audit.models import AuditLog
from apps.rbac.models import Role, RoleBinding

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def test_admin_creates_edits_and_deletes_a_custom_role(world, api):
    admin = api(world.users.admin)
    res = admin.post(
        "/api/v1/roles",
        {"code": "dba", "name": "DBA", "permissions": ["resource.view", "resource.change"]},
    )
    assert res.status_code == 201, res.json()
    role = res.json()
    assert role["builtin"] is False
    res = admin.patch(f"/api/v1/roles/{role['id']}", {"permissions": ["resource.view", "job.view"]})
    assert sorted(res.json()["permissions"]) == ["job.view", "resource.view"]
    change = AuditLog.objects.get(target_type="role", action="update").changes
    assert {"field": "permissions", "label": "權限碼", "old": "resource.change", "new": "job.view"} in change
    assert admin.delete(f"/api/v1/roles/{role['id']}").status_code == 204
    assert not Role.objects.filter(code="dba").exists()


def test_builtin_roles_are_read_only(world, api):
    ops = Role.objects.get(code="ops")
    admin = api(world.users.admin)
    assert admin.patch(f"/api/v1/roles/{ops.pk}", {"name": "x"}).status_code == 403
    assert admin.delete(f"/api/v1/roles/{ops.pk}").status_code == 403


def test_role_code_cannot_change_and_role_needs_a_code(world, api):
    admin = api(world.users.admin)
    role = admin.post("/api/v1/roles", {"code": "r1", "name": "R1", "permissions": ["resource.view"]}).json()
    assert admin.patch(f"/api/v1/roles/{role['id']}", {"code": "r2"}).status_code == 400
    assert admin.post("/api/v1/roles", {"code": "r3", "name": "R3", "permissions": []}).status_code == 400


def test_a_role_in_use_cannot_be_deleted(world, api):
    admin = api(world.users.admin)
    role = admin.post("/api/v1/roles", {"code": "r1", "name": "R1", "permissions": ["resource.view"]}).json()
    RoleBinding.objects.create(user=world.users.nobody, role_id=role["id"], node=world.pay)
    assert admin.delete(f"/api/v1/roles/{role['id']}").status_code == 409


def test_only_company_level_rbac_change_edits_roles(world, api, django_user_model):
    pay_admin = django_user_model.objects.create_user("pay_admin", password=PASSWORD)
    RoleBinding.objects.create(user=pay_admin, role=Role.objects.get(code="admin"), node=world.pay)
    res = api(pay_admin).post("/api/v1/roles", {"code": "r1", "name": "R1", "permissions": ["resource.view"]})
    assert res.status_code == 403
    assert (
        api(world.users.viewer).post("/api/v1/roles", {"code": "r1", "name": "R", "permissions": []}).status_code == 403
    )


def test_line_admin_binds_only_in_its_line_and_it_is_audited(world, api, django_user_model):
    pay_admin = django_user_model.objects.create_user("pay_admin", password=PASSWORD)
    RoleBinding.objects.create(user=pay_admin, role=Role.objects.get(code="admin"), node=world.pay)
    viewer = Role.objects.get(code="viewer")
    client = api(pay_admin)
    ok = client.post(
        "/api/v1/role-bindings", {"user": world.users.nobody.pk, "role": viewer.pk, "node": world.pay_prod.pk}
    )
    assert ok.status_code == 201, ok.json()
    out = client.post(
        "/api/v1/role-bindings", {"user": world.users.nobody.pk, "role": viewer.pk, "node": world.member.pk}
    )
    assert out.status_code == 400  # member isn't even visible to a 支付 admin
    assert client.delete(f"/api/v1/role-bindings/{ok.json()['id']}").status_code == 204
    assert list(AuditLog.objects.filter(target_type="rolebinding").values_list("action", flat=True).order_by("id")) == [
        "create",
        "delete",
    ]


def test_effective_permissions_show_where_each_code_applies(world, api):
    data = api(world.users.admin).get(f"/api/v1/users/{world.users.ops_pay.pk}/permissions").json()
    assert data["scopes"]["vm.request"] == {"everything": False, "node_ids": [world.pay.pk]}
    assert "approval.decide" not in data["scopes"]
    assert [b["role"] for b in data["bindings"]] == [Role.objects.get(code="ops").pk]


def test_effective_permissions_are_cropped_to_the_readers_scope(world, api, django_user_model):
    """A 支付 admin looking at someone with grants in 支付 and 會員 only sees the 支付 part."""
    both = django_user_model.objects.create_user("both", password=PASSWORD)
    ops = Role.objects.get(code="ops")
    RoleBinding.objects.create(user=both, role=ops, node=world.pay)
    RoleBinding.objects.create(user=both, role=ops, node=world.member)
    pay_admin = django_user_model.objects.create_user("pay_admin", password=PASSWORD)
    RoleBinding.objects.create(user=pay_admin, role=Role.objects.get(code="admin"), node=world.pay)

    data = api(pay_admin).get(f"/api/v1/users/{both.pk}/permissions").json()
    assert data["scopes"]["resource.view"]["node_ids"] == [world.pay.pk]
    assert {b["node"] for b in data["bindings"]} == {world.pay.pk}
    full = api(world.users.admin).get(f"/api/v1/users/{both.pk}/permissions").json()
    assert sorted(full["scopes"]["resource.view"]["node_ids"]) == sorted([world.pay.pk, world.member.pk])
    assert api(world.users.ops_pay).get(f"/api/v1/users/{both.pk}/permissions").status_code == 403
