"""操作稽核 (第三期): every write leaves a row, rows are scoped, and nobody can rewrite them."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.audit.models import AuditLog
from apps.collect.models import ChangeAction, ChangeRecord
from apps.rbac.models import Role, RoleBinding

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def rows(res):
    body = res.json()
    return body.get("results", body)


def test_assigning_a_resource_is_audited_with_a_diff(world, api):
    res = api(world.users.ops_pay).patch(
        f"/api/v1/resources/{world.pay_srv.pk}", {"node": world.pay_stg.pk, "remark": "搬到 staging"}
    )
    assert res.status_code == 200
    log = AuditLog.objects.get(action="update")
    assert (log.actor, log.target_type, log.target_id) == (world.users.ops_pay, "resource", str(world.pay_srv.pk))
    fields = {c["field"]: c for c in log.changes}
    assert fields["node"]["old"].endswith("prod") and fields["node"]["new"].endswith("staging")
    assert fields["remark"]["new"] == "搬到 staging"
    assert log.node_path == world.pay_stg.path and log.via == "web"


def test_no_op_save_is_not_audited(world, api):
    api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": ""})
    assert not AuditLog.objects.filter(action="update").exists()


def test_create_and_delete_are_audited(world, api):
    admin = api(world.users.admin)
    dev = admin.post("/api/v1/devices", {"name": "new-srv", "sn": "SN-NEW", "device_kind": "server"}).json()
    assert admin.delete(f"/api/v1/devices/{dev['id']}").status_code == 204
    assert list(AuditLog.objects.filter(target_name="new-srv").values_list("action", flat=True).order_by("id")) == [
        "create",
        "delete",
    ]


def test_login_success_and_failure_are_audited(world, api):
    client = api()
    client.post("/api/v1/auth/login", {"username": "ops_pay", "password": PASSWORD})
    client.post("/api/v1/auth/login", {"username": "ops_pay", "password": "wrong"})
    assert list(AuditLog.objects.order_by("id").values_list("action", "target_name")) == [
        ("login", "ops_pay"),
        ("login_failed", "ops_pay"),
    ]


def test_database_refuses_to_change_or_delete_audit_rows(world, api):
    api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "x"})
    log = AuditLog.objects.get()
    with pytest.raises(DatabaseError, match="只能新增"), transaction.atomic():
        AuditLog.objects.filter(pk=log.pk).update(actor_name="someone else")
    with pytest.raises(DatabaseError, match="只能新增"), transaction.atomic():
        log.delete()
    with pytest.raises(DatabaseError, match="只能新增"), transaction.atomic(), connection.cursor() as cur:
        cur.execute("DELETE FROM audit_auditlog")
    assert AuditLog.objects.get().actor_name == log.actor_name


def test_audit_api_is_read_only(world, api):
    admin = api(world.users.admin)
    assert admin.post("/api/v1/audit-logs", {}).status_code == 405
    api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "x"})
    pk = AuditLog.objects.get().pk
    assert admin.delete(f"/api/v1/audit-logs/{pk}").status_code == 405


def test_audit_rows_follow_the_line_at_the_time(world, api, django_user_model):
    """A line auditor sees that line's rows only; platform rows (logins, 機房) need the 公司 node."""
    api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "pay"})
    api(world.users.ops_member_stg).patch(f"/api/v1/resources/{world.esxi.pk}", {"remark": "member"})
    api(world.users.admin).patch(f"/api/v1/racks/{world.rack.pk}", {"remark": "platform"})

    pay_auditor = django_user_model.objects.create_user("pay_auditor", password=PASSWORD)
    RoleBinding.objects.create(user=pay_auditor, role=Role.objects.get(code="viewer"), node=world.pay)

    seen = {r["target_name"] for r in rows(api(pay_auditor).get("/api/v1/audit-logs"))}
    assert seen == {"pay-srv"}
    everything = {r["target_name"] for r in rows(api(world.users.viewer).get("/api/v1/audit-logs"))}
    assert {"pay-srv", "esxi-1", str(world.rack)} <= everything
    # ops has no audit.view at all
    assert api(world.users.ops_pay).get("/api/v1/audit-logs").status_code == 403
    member_row = AuditLog.objects.get(target_name="esxi-1")
    assert api(pay_auditor).get(f"/api/v1/audit-logs/{member_row.pk}").status_code == 404


def test_a_line_name_the_reader_cant_see_is_redacted(world, api, django_user_model):
    """Moving a resource out of 支付 into 會員: the 支付 auditor sees a move, not where it went."""
    api(world.users.admin).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": world.member_prod.pk})
    pay_auditor = django_user_model.objects.create_user("pay_auditor", password=PASSWORD)
    RoleBinding.objects.create(user=pay_auditor, role=Role.objects.get(code="viewer"), node=world.pay)
    # the 支付 auditor still sees who moved it out, but not where it went…
    (row,) = rows(api(pay_auditor).get("/api/v1/audit-logs"))
    assert row["actor_name"] == "admin"
    node = next(c for c in row["changes"] if c["field"] == "node")
    assert node["old"].endswith("prod") and node["new"] == "（範圍外）"
    assert api(pay_auditor).get(f"/api/v1/audit-logs/{row['id']}").status_code == 200
    # …and a 會員 auditor sees it with the old 支付 name hidden
    member_auditor = django_user_model.objects.create_user("member_auditor", password=PASSWORD)
    RoleBinding.objects.create(user=member_auditor, role=Role.objects.get(code="viewer"), node=world.member)
    (row,) = rows(api(member_auditor).get("/api/v1/audit-logs"))
    node = next(c for c in row["changes"] if c["field"] == "node")
    assert node["old"] == "（範圍外）" and node["new"].endswith("prod")


# ---------------------------------------------------------------------------------- 時間軸
def test_timeline_merges_audit_and_collect_changes_newest_first(world, api):
    ChangeRecord.objects.create(
        resource=world.pay_vm, resource_kind="vm", resource_name="pay-vm", action=ChangeAction.UPDATED, changes=[]
    )
    api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_vm.pk}", {"remark": "after collect"})
    body = api(world.users.viewer).get(f"/api/v1/timeline?resource={world.pay_vm.pk}").json()
    assert [(i["type"], i["action"]) for i in body["items"]] == [("audit", "update"), ("change", "updated")]
    assert body["next"] is None


def test_timeline_pages_without_gaps_or_repeats(world, api):
    for i in range(7):
        api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": f"r{i}"})
        ChangeRecord.objects.create(
            resource=world.pay_srv, resource_kind="server", resource_name="pay-srv", action="updated", changes=[]
        )
    client = api(world.users.viewer)
    seen, cursor = [], None
    while True:
        url = "/api/v1/timeline?limit=4" + (f"&before={cursor}" if cursor else "")
        res = client.get(url)
        assert res.status_code == 200, (url, res.json())
        body = res.json()
        seen += [(i["type"], i["id"]) for i in body["items"]]
        cursor = body["next"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 14


def test_timeline_respects_both_scopes(world, api):
    ChangeRecord.objects.create(
        resource=world.member_vm, resource_kind="vm", resource_name="member-vm", action="updated"
    )
    ChangeRecord.objects.create(resource=world.pay_vm, resource_kind="vm", resource_name="pay-vm", action="updated")
    api(world.users.admin).patch(f"/api/v1/resources/{world.member_vm.pk}", {"remark": "m"})
    items = api(world.users.ops_pay).get("/api/v1/timeline").json()["items"]
    # ops: no audit.view → only change records, and only its own line's
    assert {(i["type"], i["target_name"]) for i in items} == {("change", "pay-vm")}
    assert api(world.users.nobody).get("/api/v1/timeline").status_code == 403
