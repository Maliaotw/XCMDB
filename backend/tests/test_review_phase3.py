"""Findings of the phase-3 adversarial review, each kept as the test that reproduced it."""

import threading
import time
import uuid
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.accounts.models import LoginLog, User
from apps.audit.models import AuditLog
from apps.collect.models import CollectSource, SourceKind
from apps.provision import runner
from apps.provision.models import RequestStatus, VMRequest
from apps.provision.provisioners import SimProvisioner
from apps.rbac.models import Permission, Role, RoleBinding
from apps.virtualization.models import VirtualMachine

from .conftest import PASSWORD
from .test_vm_requests import form, submitted

pytestmark = pytest.mark.django_db


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(runner, "enqueue", lambda req, countdown=0: out.append((req.pk, countdown)))
    return out


def fresh(u):
    return User.objects.get(pk=u.pk)


def user_with(name, role, node):
    u = User.objects.create_user(username=name, password=PASSWORD)
    RoleBinding.objects.create(user=u, role=Role.objects.get(code=role), node=node)
    return u


# ------------------------------------------------------------------------------- 資料完整性
def _stale_then_retry(world, api):
    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    pk = req["id"]
    w1 = runner._claim(pk)  # worker 1 goes quiet; the reaper hands the row on
    VMRequest.objects.filter(pk=pk).update(heartbeat_at=timezone.now() - timedelta(seconds=600))
    assert runner.reap_stale(stale_seconds=60) == 1
    w2 = runner._claim(pk)
    runner._retry_or_fail(w2, "設定錯", retryable=False)
    assert api(world.users.admin).post(f"/api/v1/vm-requests/{pk}/retry").status_code == 200
    w3 = runner._claim(pk)
    return pk, w1, w3


def test_retry_never_reuses_an_attempt_number(world, api, sent):
    """F1: retry used to reset attempts to 0, so a stale attempt-1 worker passed the fence again."""
    pk, w1, w3 = _stale_then_retry(world, api)
    assert w3.attempts > w1.attempts
    assert not runner._mine(w1).exists()
    sent.clear()
    runner._retry_or_fail(w1, "stale worker timed out")  # the stale worker finally gives up…
    row = VMRequest.objects.get(pk=pk)
    assert row.running and sent == []  # …and can't unseat the live attempt or queue another build


@pytest.mark.django_db(transaction=True)
def test_a_slow_build_keeps_its_heartbeat(world, monkeypatch, settings):
    """F2: no heartbeat while build() blocked, so the reaper re-queued a live worker."""
    from rest_framework.test import APIClient

    settings.COLLECT_STALE_SECONDS = 2  # heartbeat every 1 s
    monkeypatch.setattr(runner, "enqueue", lambda req, countdown=0: None)
    ops, adm = APIClient(), APIClient()
    ops.force_authenticate(world.users.ops_pay)
    adm.force_authenticate(world.users.admin)
    req = ops.post("/api/v1/vm-requests", form(world)).json()
    req = ops.post(f"/api/v1/vm-requests/{req['id']}/submit").json()
    adm.post(f"/api/v1/approvals/{req['approval']}/approve")
    orig = SimProvisioner.build

    def slow(self):
        time.sleep(3.5)  # like WaitForTask(CreateVM_Task) on a busy vCenter: no progress() calls
        return orig(self)

    monkeypatch.setattr(SimProvisioner, "build", slow)
    t = threading.Thread(target=lambda: (runner.run(req["id"]), connection.close()))
    t.start()
    time.sleep(2.5)
    reaped = runner.reap_stale(stale_seconds=2)
    t.join()
    row = VMRequest.objects.get(pk=req["id"])
    assert reaped == 0 and row.status == RequestStatus.DONE and row.attempts == 1


def test_giving_up_after_too_many_attempts_says_why(world, api, sent):
    """F5: the 'too many attempts' branch failed with no reason and no audit row."""
    req = submitted(world, api)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    VMRequest.objects.filter(pk=req["id"]).update(attempts=3)
    runner.run(req["id"])
    row = VMRequest.objects.get(pk=req["id"])
    assert row.status == RequestStatus.FAILED and "3 次" in row.error
    assert AuditLog.objects.filter(action="provision_failed", target_id=str(row.pk)).exists()


def test_marker_matches_the_exact_request():
    """F3: 'xcmdb-request:29' used to match a VM built for request 292."""
    from types import SimpleNamespace

    from apps.provision.provisioners import has_marker

    r29 = SimpleNamespace(pk=29)
    assert has_marker("xcmdb-request:29 · 申請人 ops", r29)
    assert not has_marker("xcmdb-request:292 · 申請人 ops", r29)
    assert not has_marker("", r29)


def _vcsim(monkeypatch):
    from .test_collectors import VCSIM, _reachable

    if not _reachable(VCSIM):
        pytest.skip("vcsim not running (CI starts it)")
    from apps.collect.collectors import Credentials
    from apps.collect.collectors.vsphere import VSphereCollector
    from apps.collect.reconcile import Reconciler
    from apps.virtualization.models import Cluster

    monkeypatch.setenv("XCMDB_T_VC_USERNAME", "sim")
    monkeypatch.setenv("XCMDB_T_VC_PASSWORD", "sim")
    source = CollectSource.objects.create(
        name="vcsim", kind=SourceKind.VCENTER, endpoint=VCSIM, config={"verify_tls": False}, credential_env="XCMDB_T_VC"
    )

    def snap():
        return VSphereCollector(source, Credentials.from_env(source.credential_env)).collect()

    started = timezone.now()
    Reconciler(source, snapshot_at=started).apply(snap())
    source.refresh_from_db()
    cluster = Cluster.objects.filter(vcenter=source.vcenter).exclude(external_id="standalone").first()
    return source, cluster, snap


def test_a_snapshot_older_than_a_new_vm_doesnt_mark_it_gone(world, api, sent, monkeypatch):
    """F4: a collect that read vCenter before the VM was registered marked it 消失."""
    from apps.collect.reconcile import Reconciler

    source, cluster, snap = _vcsim(monkeypatch)
    started = timezone.now()
    before = snap()  # a collect job is mid-run…
    req = submitted(world, api, cluster=cluster.pk, name=f"pay-r5-{uuid.uuid4().hex[:6]}")
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    runner.run(req["id"])  # …provisioning registers the VM…
    row = VMRequest.objects.get(pk=req["id"])
    assert row.status == RequestStatus.DONE, row.log
    Reconciler(source, snapshot_at=started).apply(before)  # …then the older snapshot is applied
    assert VirtualMachine.objects.get(uuid=row.vm_uuid).gone_at is None


def test_another_requests_vm_is_never_adopted(world, api, sent, monkeypatch):
    """F3 on vcsim: request N must not take over the VM built for request N2 with the same name."""
    import ssl

    from pyVim.connect import Disconnect, SmartConnect

    from apps.provision.provisioners import VSphereProvisioner

    source, cluster, _snap = _vcsim(monkeypatch)
    name = f"web-{uuid.uuid4().hex[:6]}"
    req = submitted(world, api, cluster=cluster.pk, name=name)
    other = VMRequest(
        pk=req["id"] * 10 + 2,
        name=name,
        cluster=cluster,
        requester=world.users.ops_pay,
        node=world.pay_prod,
        disk_gb=10,
    )
    host, port = source.endpoint.split(":")
    si = SmartConnect(host=host, port=int(port), user="u", pwd="p", sslContext=ssl._create_unverified_context())
    try:
        built_other = VSphereProvisioner(other, lambda m: None, source)._build(si)
    finally:
        Disconnect(si)
    api(world.users.admin).post(f"/api/v1/approvals/{req['approval']}/approve")
    runner.run(req["id"])
    row = VMRequest.objects.get(pk=req["id"])
    assert row.vm_uuid and row.vm_uuid != built_other.uuid, row.log


# ------------------------------------------------------------------------------- 權限範圍
def test_vm_names_of_another_line_cant_be_probed(world, api, sent):
    """Scope 1: a cluster-wide unique name told 會員 which names 支付 had used."""
    submitted(world, api, name="pay-secret-01")
    res = api(world.users.ops_member_stg).post(
        "/api/v1/vm-requests", form(world, node=world.member_stg.pk, name="pay-secret-01")
    )
    assert res.status_code == 201, res.json()


@pytest.mark.django_db(transaction=True)
def test_an_edit_racing_submit_waits_for_it_instead_of_rewriting_it(world, monkeypatch):
    """Scope 2: an edit read the row unlocked and saved it whole, so a submit + approve that landed
    in between was turned back into a draft. Now the edit holds the row lock: the submit waits and
    then sends the edited draft."""
    from rest_framework.test import APIClient

    from apps.provision import services, views

    monkeypatch.setattr(runner, "enqueue", lambda req, countdown=0: None)
    ops = APIClient()
    ops.force_authenticate(world.users.ops_pay)
    pk = ops.post("/api/v1/vm-requests", form(world, name="race-1")).json()["id"]
    orig = views.VMRequestViewSet._check_target
    result = {}

    def submit_from_another_connection():
        try:
            result["submit"] = services.submit(VMRequest.objects.get(pk=pk), world.users.ops_pay).status
        finally:
            connection.close()

    def concurrent(self, serializer):
        other = threading.Thread(target=submit_from_another_connection)
        other.start()
        other.join(timeout=1.5)  # blocks on the row lock this edit holds
        result["submit_finished_during_edit"] = not other.is_alive()
        result["thread"] = other
        return orig(self, serializer)

    monkeypatch.setattr(views.VMRequestViewSet, "_check_target", concurrent)
    res = ops.patch(f"/api/v1/vm-requests/{pk}", {"cpu": 32})
    result["thread"].join(timeout=10)
    row = VMRequest.objects.get(pk=pk)
    assert res.status_code == 200 and result["submit_finished_during_edit"] is False
    assert result["submit"] == RequestStatus.PENDING
    assert row.status == RequestStatus.PENDING and row.approval_id and row.cpu == 32


def test_role_binding_filters_are_not_an_existence_oracle(world, api):
    pay_rbac = user_with("pay_rbac", "viewer", world.pay)
    client = api(pay_rbac)
    assert client.get(f"/api/v1/role-bindings?node={world.member_stg.pk}").status_code == 200
    assert client.get("/api/v1/role-bindings?node=999999").status_code == 200
    assert client.get(f"/api/v1/role-bindings?node={world.member_stg.pk}").json()["count"] == 0


def test_role_binding_counts_follow_the_readers_scope(world, api):
    pay_rbac = user_with("pay_rbac", "viewer", world.pay)
    counts = {r["code"]: r["binding_count"] for r in api(pay_rbac).get("/api/v1/roles").json()}
    assert counts["ops"] == 1  # ops_pay only, not ops_member_stg


def test_removing_a_grant_needs_what_it_grants(world, api):
    role = Role.objects.create(code="line-rbac", name="line rbac")
    role.permissions.set(Permission.objects.filter(code__in=["rbac.view", "rbac.change", "business.view"]))
    rbac_only = User.objects.create_user(username="lr", password=PASSWORD)
    RoleBinding.objects.create(user=rbac_only, role=role, node=world.pay)
    victim = user_with("pay_admin", "admin", world.pay)
    binding = RoleBinding.objects.get(user=victim)
    assert api(rbac_only).delete(f"/api/v1/role-bindings/{binding.pk}").status_code == 403
    assert RoleBinding.objects.filter(pk=binding.pk).exists()


def test_vm_request_hides_a_line_owned_vcenter(world, api):
    pk = api(world.users.ops_pay).post("/api/v1/vm-requests", form(world, name="pay-x")).json()["id"]
    src = CollectSource.objects.create(name="member-vc", kind=SourceKind.VCENTER, node=world.member)
    CollectSource.objects.filter(pk=src.pk).update(vcenter=world.vc)
    body = api(fresh(world.users.ops_pay)).get(f"/api/v1/vm-requests/{pk}").json()
    assert body["cluster_name"] == "（範圍外）"


@pytest.mark.parametrize("param", ["resource=abc", "actor=abc", "before=nope"])
def test_timeline_bad_parameters_are_400(world, api, param):
    assert api(world.users.viewer).get(f"/api/v1/timeline?{param}").status_code == 400


# ------------------------------------------------------------------------------- 登入、平台物件、採集憑證
def test_line_admin_cannot_create_platform_objects(world, api):
    pay_admin = user_with("pay_admin", "admin", world.pay)
    assert api(pay_admin).post("/api/v1/idcs", {"name": "rogue", "code": "rogue"}).status_code == 403
    assert api(pay_admin).post("/api/v1/racks", {"idc": world.idc.pk, "name": "Z99"}).status_code == 403
    assert api(world.users.admin).post("/api/v1/idcs", {"name": "ok", "code": "ok"}).status_code == 201


def test_a_node_limited_token_cannot_create_platform_objects(world, api):
    su = User.objects.create_superuser("root", password=PASSWORD)
    raw = (
        api(su)
        .post("/api/v1/me/tokens", {"name": "t", "codes": ["idc.change", "idc.view"], "node": world.pay.pk})
        .json()
    )
    from rest_framework.test import APIClient

    bot = APIClient()
    bot.credentials(HTTP_AUTHORIZATION=f"Token {raw['token']}")
    assert bot.post("/api/v1/idcs", {"name": "rogue", "code": "rogue"}).status_code == 403


@pytest.mark.parametrize("kind", ["aws", "aliyun"])
def test_cloud_sources_need_credentials(world, api, kind):
    res = api(world.users.admin).post("/api/v1/collect-sources", {"name": "c", "kind": kind}, format="json")
    assert res.status_code == 400 and "credential_env" in res.json()["errors"]


def test_aws_collector_never_falls_back_to_ambient_credentials(monkeypatch):
    from types import SimpleNamespace

    from apps.collect.collectors import Credentials
    from apps.collect.collectors.base import ConfigError
    from apps.collect.collectors.cloud import AwsProvider

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "fake-ambient-worker-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake")
    src = SimpleNamespace(endpoint="", config={})
    with pytest.raises(ConfigError, match="沒有 AWS 憑證"):
        AwsProvider(src, Credentials())


def test_line_admin_cannot_change_how_platform_credentials_are_sent(world, api):
    pay_admin = user_with("pay_admin", "admin", world.pay)
    src = CollectSource.objects.create(
        name="bmc",
        kind=SourceKind.REDFISH,
        endpoint="https://bmc.example",
        credential_env="XCMDB_IDRAC",
        node=world.pay,
    )
    client = api(pay_admin)
    url = f"/api/v1/collect-sources/{src.pk}"
    assert client.patch(url, {"config": {"verify_tls": False}}, format="json").status_code == 403
    assert client.patch(url, {"kind": "vcenter"}, format="json").status_code == 403
    assert client.patch(url, {"interval_minutes": 30}, format="json").status_code == 200


def test_redfish_never_follows_a_link_to_another_host():
    from types import SimpleNamespace

    from apps.collect.collectors import Credentials
    from apps.collect.collectors.base import CollectError
    from apps.collect.collectors.redfish import RedfishCollector

    c = RedfishCollector(
        SimpleNamespace(endpoint="https://bmc.example", config={}), Credentials(username="root", password="calvin")
    )
    for link in ("@evil.example/steal", "https://evil.example/redfish/v1", "//evil.example/x"):
        with pytest.raises(CollectError, match="別台主機"):
            c._get(link)


def test_django_admin_logins_are_logged(world, client):
    client.post("/admin/login/", {"username": "admin", "password": "wrong"})
    assert LoginLog.objects.filter(username="admin", success=False).exists()
    assert AuditLog.objects.filter(action="login_failed", target_type="admin").exists()
