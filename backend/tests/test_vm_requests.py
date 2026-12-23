"""VM 申請 → 審批 → 佈建 (第三期)."""

import threading

import pytest
from django.db import IntegrityError, connection, transaction

from apps.approvals.models import ApprovalRequest, ApprovalStatus
from apps.audit.models import AuditLog
from apps.collect.models import ChangeRecord
from apps.provision import runner
from apps.provision.models import RequestStatus, VMRequest
from apps.provision.provisioners import ProvisionConfigError
from apps.rbac.models import Role, RoleBinding
from apps.virtualization.models import VirtualMachine

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def sent(monkeypatch):
    """Celery messages the code tried to send (provisioning runs only when a test says so)."""
    out = []
    monkeypatch.setattr(runner, "enqueue", lambda req, countdown=0: out.append((req.pk, countdown)))
    return out


def form(world, **kw):
    return {
        "node": world.pay_prod.pk,
        "cluster": world.cluster.pk,
        "name": "pay-api-new-01",
        "cpu": 4,
        "memory_gb": 8,
        "disk_gb": 100,
        "network": "VM Network",
        "os": "ubuntu-24.04",
        "reason": "支付 API 擴容",
    } | kw


def draft(world, api, user=None, **kw):
    res = api(user or world.users.ops_pay).post("/api/v1/vm-requests", form(world, **kw))
    assert res.status_code == 201, res.json()
    return res.json()


def submitted(world, api, user=None, **kw):
    body = draft(world, api, user, **kw)
    res = api(user or world.users.ops_pay).post(f"/api/v1/vm-requests/{body['id']}/submit")
    assert res.status_code == 200, res.json()
    return res.json()


# ---------------------------------------------------------------------------------- the happy path
def test_ops_submits_admin_approves_vm_lands_in_the_line(world, api, sent):
    req = submitted(world, api)
    assert req["status"] == "pending" and req["approval"]

    res = api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve", {"comment": "ok"})
    assert res.status_code == 200, res.json()
    assert res.json()["status"] == "approved"
    assert VMRequest.objects.get(pk=req["id"]).status == RequestStatus.PROVISIONING
    assert sent == [(req["id"], 0)]

    runner.run(req["id"])  # what the Celery task does; this cluster has no vCenter source → simulator

    done = api(world.users.ops_pay).get(f"/api/v1/vm-requests/{req['id']}").json()
    assert done["status"] == "done" and done["provisioner"] == "sim"
    vm = VirtualMachine.objects.get(pk=done["vm"])
    assert vm.node == world.pay_prod and vm.owner == world.users.ops_pay
    assert (vm.name, vm.cpu, vm.memory_gb, vm.disk_gb) == ("pay-api-new-01", 4, 8, 100)
    # the requester sees the new VM in their own resource list…
    names = {r["name"] for r in api(world.users.ops_pay).get("/api/v1/vms?page_size=100").json()["results"]}
    assert "pay-api-new-01" in names
    # …and the whole story is on the audit trail
    actions = list(
        AuditLog.objects.filter(target_type__in=["vmrequest", "approval"])
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == ["create", "submit", "approve", "provision"]
    assert ChangeRecord.objects.filter(resource=vm, action="created").exists()


def test_running_the_task_twice_builds_one_vm(world, api, sent):
    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    runner.run(req["id"])
    runner.run(req["id"])  # duplicate / late Celery message
    assert VirtualMachine.objects.filter(name="pay-api-new-01").count() == 1
    assert VMRequest.objects.get(pk=req["id"]).attempts == 1


def test_reject_and_withdraw(world, api, sent):
    a = submitted(world, api)
    res = api(world.users.admin).post(f"/api/v1/approvals/{a['approval']}/reject", {"comment": "規格太大"})
    assert res.status_code == 200
    got = api(world.users.ops_pay).get(f"/api/v1/vm-requests/{a['id']}").json()
    assert got["status"] == "rejected" and got["decision_comment"] == "規格太大"

    b = submitted(world, api, name="pay-api-new-02")
    assert api(world.users.ops_pay).post(f"/api/v1/vm-requests/{b['id']}/withdraw").json()["status"] == "withdrawn"
    assert ApprovalRequest.objects.get(pk=b["approval"]).status == ApprovalStatus.WITHDRAWN
    # a withdrawn request can't be approved any more
    assert api(world.users.admin).post(f"/api/v1/approvals/{b['approval']}/approve").status_code == 409
    assert sent == []


# ---------------------------------------------------------------------------------- state machine
def test_only_drafts_can_be_edited_or_submitted(world, api, sent):
    req = submitted(world, api)
    ops = api(world.users.ops_pay)
    assert ops.patch(f"/api/v1/vm-requests/{req['id']}", {"cpu": 16}).status_code == 409
    assert ops.post(f"/api/v1/vm-requests/{req['id']}/submit").status_code == 409
    assert api(world.users.admin).post(f"/api/v1/vm-requests/{req['id']}/retry").status_code == 409


def test_draft_edit_then_submit(world, api, sent):
    body = draft(world, api)
    ops = api(world.users.ops_pay)
    assert ops.patch(f"/api/v1/vm-requests/{body['id']}", {"cpu": 8}).json()["cpu"] == 8
    assert ops.post(f"/api/v1/vm-requests/{body['id']}/submit").json()["status"] == "pending"


@pytest.mark.parametrize(
    ("field", "value"),
    [("name", "Pay_API"), ("cpu", 0), ("cpu", 64), ("memory_gb", 0), ("disk_gb", 5), ("os", "macos")],
)
def test_form_is_validated(world, api, field, value):
    res = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world, **{field: value}))
    assert res.status_code == 400 and field in res.json()["errors"]


def test_target_must_be_an_environment(world, api):
    res = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world, node=world.pay_api.pk))
    assert res.status_code == 400 and "node" in res.json()["errors"]


def test_two_open_requests_cannot_share_a_name_in_a_cluster(world, api, sent):
    draft(world, api)
    res = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world))
    assert res.status_code == 400 and "同名" in str(res.json()), res.json()
    # …but once the first is withdrawn the name is free again
    first = VMRequest.objects.get()
    assert api(world.users.ops_pay).post(f"/api/v1/vm-requests/{first.pk}/withdraw").status_code == 200
    res = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world))
    assert res.status_code == 201, res.json()


# ---------------------------------------------------------------------------------- 權限
def test_ops_cannot_request_vms_in_another_line(world, api):
    res = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world, node=world.member_prod.pk))
    assert res.status_code == 400  # node outside scope looks like a missing node (no existence oracle)
    res = api(world.users.viewer).post("/api/v1/vm-requests", form(world))
    assert res.status_code == 403  # sees the node, but has no vm.request
    assert VMRequest.objects.count() == 0


def test_requests_are_scoped_by_line(world, api, sent):
    pay = submitted(world, api)
    member = submitted(world, api, user=world.users.ops_member_stg, node=world.member_stg.pk, name="member-new")
    ids = lambda u: {r["id"] for r in api(u).get("/api/v1/vm-requests").json()["results"]}  # noqa: E731
    assert ids(world.users.ops_pay) == {pay["id"]}
    assert ids(world.users.ops_member_stg) == {member["id"]}
    assert ids(world.users.viewer) == {pay["id"], member["id"]}
    assert api(world.users.ops_pay).get(f"/api/v1/vm-requests/{member['id']}").status_code == 404
    assert api(world.users.ops_pay).get(f"/api/v1/approvals/{member['approval']}").status_code == 404
    assert api(world.users.nobody).get("/api/v1/vm-requests").status_code == 403


def test_only_the_requester_changes_their_request(world, api, sent):
    other = world.users.nobody
    RoleBinding.objects.create(user=other, role=Role.objects.get(code="ops"), node=world.pay)
    body = draft(world, api)
    assert api(other).patch(f"/api/v1/vm-requests/{body['id']}", {"cpu": 1}).status_code == 403
    assert api(other).post(f"/api/v1/vm-requests/{body['id']}/submit").status_code == 403
    assert api(other).post(f"/api/v1/vm-requests/{body['id']}/withdraw").status_code == 403


def test_viewer_and_ops_cannot_approve(world, api, sent):
    req = submitted(world, api)
    for user in (world.users.viewer, world.users.ops_pay, world.users.ops_member_stg):
        assert api(user).post(f"/api/v1/approvals/{req['approval']}/approve").status_code in (403, 404)
    assert ApprovalRequest.objects.get(pk=req["approval"]).status == ApprovalStatus.PENDING


def test_line_admin_approves_only_its_line(world, api, django_user_model, sent):
    pay_admin = django_user_model.objects.create_user("pay_admin", password=PASSWORD)
    RoleBinding.objects.create(user=pay_admin, role=Role.objects.get(code="admin"), node=world.pay)
    pay = submitted(world, api)
    member = submitted(world, api, user=world.users.ops_member_stg, node=world.member_stg.pk, name="member-new")
    assert api(pay_admin).post(f"/api/v1/approvals/{member['approval']}/approve").status_code == 404
    assert api(pay_admin).post(f"/api/v1/approvals/{pay['approval']}/approve").status_code == 200
    listed = api(pay_admin).get("/api/v1/approvals?status=pending").json()["results"]
    assert [a["id"] for a in listed] == []  # pay's is decided; member's is out of scope


def test_nobody_approves_their_own_request(world, api, sent):
    req = submitted(world, api, user=world.users.admin)
    res = api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    assert res.status_code == 403
    assert api(world.users.admin).get(f"/api/v1/approvals/{req['approval']}").json()["can_decide"] is False


def test_database_refuses_self_approval_even_without_the_api(world, api, sent):
    req = submitted(world, api)
    approval = ApprovalRequest.objects.get(pk=req["approval"])
    with pytest.raises(IntegrityError), transaction.atomic():
        ApprovalRequest.objects.filter(pk=approval.pk).update(
            status="approved", decided_by=world.users.ops_pay, decided_at=approval.created_at
        )


def test_retry_after_failure_needs_approval_rights(world, api, sent, monkeypatch):
    from apps.provision.provisioners import SimProvisioner

    def boom(self):
        raise ProvisionConfigError("叢集沒有網段「VM Network」")

    monkeypatch.setattr(SimProvisioner, "build", boom)
    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    runner.run(req["id"])
    failed = VMRequest.objects.get(pk=req["id"])
    assert failed.status == RequestStatus.FAILED and "網段" in failed.error and failed.attempts == 1

    assert api(world.users.ops_pay).post(f"/api/v1/vm-requests/{req['id']}/retry").status_code == 403
    monkeypatch.undo()
    monkeypatch.setattr(runner, "enqueue", lambda r, countdown=0: None)
    assert api(world.users.admin).post(f"/api/v1/vm-requests/{req['id']}/retry").json()["status"] == "provisioning"
    runner.run(req["id"])
    assert VMRequest.objects.get(pk=req["id"]).status == RequestStatus.DONE


def test_transient_failures_retry_then_fail(world, api, sent, monkeypatch):
    from apps.provision.provisioners import ProvisionError, SimProvisioner

    monkeypatch.setattr(SimProvisioner, "build", lambda self: (_ for _ in ()).throw(ProvisionError("連不上 vCenter")))
    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    for _ in range(3):
        runner.run(req["id"])
    row = VMRequest.objects.get(pk=req["id"])
    assert row.status == RequestStatus.FAILED and row.attempts == 3 and not row.running
    assert len(sent) == 3  # approve + 2 retries; the third failure stops


def test_reaper_requeues_a_dead_worker(world, api, sent, settings):
    from datetime import timedelta

    from django.utils import timezone

    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    VMRequest.objects.filter(pk=req["id"]).update(
        running=True, attempts=1, heartbeat_at=timezone.now() - timedelta(seconds=600)
    )
    assert runner.reap_stale(stale_seconds=60) == 1
    row = VMRequest.objects.get(pk=req["id"])
    assert not row.running and row.status == RequestStatus.PROVISIONING
    runner.run(req["id"])
    assert VMRequest.objects.get(pk=req["id"]).status == RequestStatus.DONE


# ---------------------------------------------------------------------------------- 並發
@pytest.mark.django_db(transaction=True)
def test_two_admins_approving_at_once_decide_it_once(world, django_user_model, monkeypatch):
    """驗收：同一張申請單不能被核准兩次。Two real connections race on one pending request."""
    from rest_framework.test import APIClient

    monkeypatch.setattr(runner, "enqueue", lambda req, countdown=0: None)
    admin2 = django_user_model.objects.create_user("admin2", password=PASSWORD)
    RoleBinding.objects.create(user=admin2, role=Role.objects.get(code="admin"), node=world.root)
    ops = APIClient()
    ops.force_authenticate(world.users.ops_pay)
    req = ops.post("/api/v1/vm-requests", form(world)).json()
    req = ops.post(f"/api/v1/vm-requests/{req['id']}/submit").json()

    barrier = threading.Barrier(2)
    results = {}

    def worker(user):
        client = APIClient()
        client.force_authenticate(user)
        try:
            barrier.wait()
            results[user.username] = client.post(f"/api/v1/approvals/{req['approval']}/approve").status_code
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(u,)) for u in (world.users.admin, admin2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results.values()) == [200, 409], results
    assert AuditLog.objects.filter(action="approve").count() == 1
    assert VMRequest.objects.get(pk=req["id"]).status == RequestStatus.PROVISIONING


# ---------------------------------------------------------------------------------- vcsim（CI 有開）
@pytest.mark.django_db
def test_provisioning_on_a_collected_cluster_builds_in_vcsim_and_the_next_collect_adopts_it(
    world, api, sent, monkeypatch
):
    import uuid

    from .test_collectors import VCSIM, _reachable

    if not _reachable(VCSIM):
        pytest.skip("vcsim not running (CI starts it)")
    from apps.collect.collectors import Credentials
    from apps.collect.collectors.vsphere import VSphereCollector
    from apps.collect.models import CollectSource, SourceKind
    from apps.collect.reconcile import Reconciler
    from apps.virtualization.models import Cluster

    monkeypatch.setenv("XCMDB_T_VC_USERNAME", "sim")
    monkeypatch.setenv("XCMDB_T_VC_PASSWORD", "sim")
    source = CollectSource.objects.create(
        name="vcsim", kind=SourceKind.VCENTER, endpoint=VCSIM, config={"verify_tls": False}, credential_env="XCMDB_T_VC"
    )

    def collect():
        snap = VSphereCollector(source, Credentials.from_env(source.credential_env)).collect()
        return Reconciler(source).apply(snap)

    collect()
    source.refresh_from_db()
    cluster = Cluster.objects.filter(vcenter=source.vcenter).exclude(external_id="standalone").first()
    name = f"pay-vcsim-{uuid.uuid4().hex[:6]}"
    req = submitted(world, api, cluster=cluster.pk, name=name)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    runner.run(req["id"])

    row = VMRequest.objects.get(pk=req["id"])
    assert row.status == RequestStatus.DONE, row.log
    assert row.provisioner == "vsphere"
    vm = VirtualMachine.objects.get(uuid=row.vm_uuid)
    assert vm.node == world.pay_prod and vm.hypervisor is not None and vm.hypervisor.cluster == cluster

    # The VM really exists upstream: the next collect finds it and keeps the one CMDB row and its line.
    collect()
    assert VirtualMachine.objects.filter(uuid=row.vm_uuid).count() == 1
    vm.refresh_from_db()
    assert vm.node == world.pay_prod and vm.collected_by == source and vm.gone_at is None
