"""Regression tests for the phase-2 adversarial review (rev-1: scope, rev-2: data integrity).

Each test is the review's repro turned into the behaviour we want (pstack: verified findings
become permanent tests).
"""

import pytest

from apps.cloud.models import CloudInstance
from apps.collect.collectors.base import Credentials
from apps.collect.models import AttributionRule, ChangeRecord, CollectSource, Job, RuleMatch, SourceKind
from apps.collect.reconcile import Reconciler
from apps.rbac.models import Role, RoleBinding
from apps.virtualization.models import Cluster, Hypervisor, VCenter, VirtualMachine

from .collect_helpers import PAY_TAGS, aws_source, cloud_snapshot, vc_snapshot, vc_source

pytestmark = pytest.mark.django_db


def run(source, snap):
    source.refresh_from_db()
    return Reconciler(source).apply(snap)


@pytest.fixture
def pay_admin(world):
    """The built-in admin role bound at the Pay line only: collect.change on Pay, not on the root."""
    from apps.accounts.models import User

    u = User.objects.create_user(username="pay_admin", password="x")
    RoleBinding.objects.create(user=u, role=Role.objects.get(code="admin"), node=world.pay)
    return u


# ------------------------------------------------------------------ rev-1 #1 credentials / endpoint
def test_credential_env_must_be_an_xcmdb_prefix(world, api):
    for bad in ("DEMO", "DJANGO_SECRET", "xcmdb_lower", "XCMDB_"):
        res = api(world.users.admin).post(
            "/api/v1/collect-sources", {"name": f"s-{bad}", "kind": "aws", "credential_env": bad}, format="json"
        )
        assert res.status_code == 400, bad
    ok = api(world.users.admin).post(
        "/api/v1/collect-sources", {"name": "s-ok", "kind": "aws", "credential_env": "XCMDB_AWS_PROD"}, format="json"
    )
    assert ok.status_code == 201


def test_line_admin_cannot_set_endpoint_or_credentials(world, api, pay_admin):
    client = api(pay_admin)
    body = {"name": "pay-aws", "kind": "aws", "node": world.pay.pk}
    assert (
        client.post("/api/v1/collect-sources", body | {"credential_env": "XCMDB_MOTO"}, format="json").status_code
        == 403
    )
    assert (
        client.post("/api/v1/collect-sources", body | {"endpoint": "http://evil.example"}, format="json").status_code
        == 403
    )
    # A cloud source without credentials would run on the worker's own credentials: refused (phase-3 review).
    res = client.post("/api/v1/collect-sources", body, format="json")
    assert res.status_code == 400 and "credential_env" in res.json()["errors"], res.json()
    res = client.post("/api/v1/collect-sources", body | {"kind": "redfish"}, format="json")
    assert res.status_code == 201, res.json()
    src_id = res.json()["id"]
    assert (
        client.patch(
            f"/api/v1/collect-sources/{src_id}", {"endpoint": "http://evil.example"}, format="json"
        ).status_code
        == 403
    )
    assert client.patch(f"/api/v1/collect-sources/{src_id}", {"interval_minutes": 60}, format="json").status_code == 200


def test_from_env_cannot_reach_demo_password_through_validation():
    # The model check is the serializer; from_env itself still reads whatever prefix it is given.
    assert Credentials.from_env("XCMDB_NOT_SET").password == ""


# ------------------------------------------------------------------ rev-1 #2 line source stays in its line
def test_line_source_does_not_take_over_another_lines_or_unassigned_rows(world):
    src = aws_source("pay-aws", node=world.pay)
    world.member_ec2.region = world.region  # same account/region as the snapshot below
    snap = cloud_snapshot([("i-2", "pwned", {}), ("i-new", "new-one", {})], account=world.region.account.account_id)
    snap.items[0] = snap.items[0].__class__("region", world.region.code, {"code": world.region.code, "name": ""})
    snap.items = [i for i in snap.items if i.kind != "vpc"]
    for idx, i in enumerate(snap.items):
        if i.kind == "cloud_instance":
            snap.items[idx] = i.__class__(
                i.kind,
                f"{world.region.code}/{i.fields['instance_id']}",
                i.fields | {"vpc_id": None},
                i.tags,
                world.region.code,
            )
    # The seed account exists unclaimed; a platform admin linking it to a line source is allowed.
    stats = run(src, snap)
    world.member_ec2.refresh_from_db()
    assert world.member_ec2.name == "member-ec2" and world.member_ec2.collected_by is None
    assert stats["skipped"] == 1 and stats["created"] == 1


def test_line_source_puts_new_resources_inside_its_line_even_if_tagged_for_another(world):
    src = aws_source("pay-aws", node=world.pay)
    run(
        src,
        cloud_snapshot(
            [("i-1", "x", {"business": "member", "service": "member-api", "env": "prod"}), ("i-2", "y", {})]
        ),
    )
    nodes = {i.instance_id: i.node for i in CloudInstance.objects.filter(collected_by=src)}
    assert nodes == {"i-1": world.pay, "i-2": world.pay}


def test_line_source_with_a_matching_tag_inside_its_line_goes_deeper(world):
    src = aws_source("pay-aws", node=world.pay)
    run(src, cloud_snapshot([("i-1", "x", PAY_TAGS)]))
    assert CloudInstance.objects.get(collected_by=src).node == world.pay_prod


def test_vcenter_source_never_takes_over_an_existing_vcenter_by_name(world):
    from apps.collect.collectors.base import ConfigError

    src = CollectSource.objects.create(name="vc", kind=SourceKind.VCENTER, endpoint="evil.example:443", node=world.pay)
    with pytest.raises(ConfigError, match="已經有名為"):
        run(src, vc_snapshot([("u-x", "x", {})]))
    world.vc.refresh_from_db()
    assert world.vc.host == "vc.example"


# ------------------------------------------------------------------ rev-1 #3–#7 leaks
def test_skipped_rows_are_counted_never_named_in_the_job(world, monkeypatch, settings):
    from apps.collect import runner

    from .test_jobs import FakeCollector

    settings.COLLECT_RETRY_BACKOFF = [0]
    a, b = vc_source("vc-a"), vc_source("vc-b")
    run(a, vc_snapshot([("u-same", "secret-vm-name", {})]))
    FakeCollector.snapshot = vc_snapshot([("u-same", "secret-vm-name", {})])
    FakeCollector.failures, FakeCollector.on_collect = [], None
    monkeypatch.setattr(runner, "get_collector", lambda kind: FakeCollector)
    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: None)
    job, _ = runner.start_job(b)
    runner.run_job(job.pk)
    job.refresh_from_db()
    assert job.status == "succeeded" and job.stats["skipped"] == 1
    assert "secret-vm-name" not in job.log + job.error and "vc-a" not in job.log + job.error


def test_id_filters_answer_the_same_for_out_of_scope_and_missing(world, api):
    member_src = CollectSource.objects.create(name="member-aws", kind="aws", node=world.member)
    job = Job.objects.create(source=member_src, status="succeeded")
    ops = api(world.users.ops_pay)
    for q in (f"source={member_src.pk}", f"job={job.pk}", f"resource={world.member_ec2.pk}"):
        a = ops.get(f"/api/v1/changes?{q}")
        b = ops.get("/api/v1/changes?" + q.split("=")[0] + "=999999")
        assert (a.status_code, a.json()["count"]) == (b.status_code, b.json()["count"]) == (200, 0), q
    assert (
        ops.get(f"/api/v1/jobs?source={member_src.pk}").status_code == ops.get("/api/v1/jobs?source=999999").status_code
    )


def test_line_owned_cloud_account_and_vcenter_are_hidden_from_other_lines(world, api):
    src = aws_source("pay-aws", node=world.pay)
    run(src, cloud_snapshot([("i-1", "x", PAY_TAGS)], account="pay-acct"))
    vsrc = CollectSource.objects.create(name="pay-vc", kind="vcenter", endpoint="vc:443", node=world.pay)
    run(vsrc, vc_snapshot([("u-1", "pay-vm-1", PAY_TAGS)]))
    member = api(world.users.ops_member_stg)
    assert "pay-acct" not in {a["account_id"] for a in member.get("/api/v1/cloud-accounts").json()["results"]}
    assert "pay-vc" not in {v["name"] for v in member.get("/api/v1/vcenters").json()["results"]}
    assert all(c["vcenter_name"] != "pay-vc" for c in member.get("/api/v1/clusters").json()["results"])
    assert "esx-sim-1" not in {h["name"] for h in member.get("/api/v1/hypervisors").json()["results"]}
    pay = api(world.users.ops_pay)
    assert "pay-acct" in {a["account_id"] for a in pay.get("/api/v1/cloud-accounts").json()["results"]}


def test_source_name_is_redacted_when_the_reader_cannot_open_the_source(world, api):
    platform = aws_source("platform-aws")
    run(platform, cloud_snapshot([("i-9", "pay-from-platform", PAY_TAGS)]))
    ops = api(world.users.ops_pay)
    res = ops.get("/api/v1/resources?q=pay-from-platform").json()["results"][0]
    assert res["collected_by_name"] == "（範圍外）"
    change = ops.get("/api/v1/changes?q=pay-from-platform").json()["results"][0]
    assert change["source_name"] == "（範圍外）"
    admin_res = api(world.users.admin).get("/api/v1/resources?q=pay-from-platform").json()["results"][0]
    assert admin_res["collected_by_name"] == "platform-aws"


def test_old_line_in_a_change_is_redacted_after_the_resource_moved(world, api):
    src = aws_source("platform-aws")
    run(src, cloud_snapshot([("i-7", "x7", {"business": "member"})]))
    inst = CloudInstance.objects.get(collected_by=src)
    inst.node = world.pay_stg
    inst.save()
    rec = api(world.users.ops_pay).get(f"/api/v1/changes?resource={inst.pk}").json()["results"][0]
    node_change = next(c for c in rec["changes"] if c["field"] == "node")
    assert node_change["new"] == "（範圍外）" and "Member" not in str(rec)


def test_rules_are_listed_only_for_nodes_the_reader_can_see_and_written_only_at_root(world, api, pay_admin):
    AttributionRule.objects.create(match=RuleMatch.NAME_PREFIX, value="pay-secret-", node=world.pay_prod)
    AttributionRule.objects.create(match=RuleMatch.NAME_PREFIX, value="member-", node=world.member_prod)
    assert [
        r["value"] for r in api(world.users.ops_member_stg).get("/api/v1/attribution-rules").json()["results"]
    ] == []
    assert [r["value"] for r in api(world.users.ops_pay).get("/api/v1/attribution-rules").json()["results"]] == [
        "pay-secret-"
    ]
    body = {"match": "name_prefix", "value": "steal-", "node": world.pay_prod.pk}
    assert api(pay_admin).post("/api/v1/attribution-rules", body, format="json").status_code == 403


# ------------------------------------------------------------------ rev-2 data integrity
def test_same_host_name_in_two_vcenters_stays_two_hosts(world):
    a, b = vc_source("vc-tpe"), vc_source("vc-hk")
    run(a, vc_snapshot([("u-a", "a", {})]))
    run(b, vc_snapshot([("u-b", "b", {})]))
    run(a, vc_snapshot([("u-a", "a", {})]))
    hosts = Hypervisor.objects.filter(name="esx-sim-1")
    assert hosts.count() == 2
    assert VirtualMachine.objects.get(uuid="u-a").hypervisor.cluster.vcenter.name == "vc-tpe"
    assert VirtualMachine.objects.get(uuid="u-b").hypervisor.cluster.vcenter.name == "vc-hk"


def test_two_clusters_with_one_name_and_swapped_names_do_not_break_the_source(world):
    from apps.collect.collectors.base import Item

    src = vc_source()
    snap = vc_snapshot([])
    snap.items = [i for i in snap.items if i.kind != "hypervisor"]
    snap.items[0] = Item("cluster", "domain-c1", {"name": "Prod"})
    snap.items.append(Item("cluster", "domain-c2", {"name": "Prod"}))
    run(src, snap)
    assert Cluster.objects.filter(vcenter__name="vc-test").count() == 2
    snap.items[0] = Item("cluster", "domain-c1", {"name": "B"})
    snap.items[1] = Item("cluster", "domain-c2", {"name": "A"})
    run(src, snap)
    snap.items[0] = Item("cluster", "domain-c1", {"name": "A"})
    snap.items[1] = Item("cluster", "domain-c2", {"name": "B"})
    run(src, snap)
    run(src, snap)  # converges once the names are free
    assert dict(Cluster.objects.filter(vcenter__name="vc-test").values_list("external_id", "name")) == {
        "domain-c1": "A",
        "domain-c2": "B",
    }


def test_duplicate_cluster_key_in_one_snapshot_is_applied_once(world):
    from apps.collect.collectors.base import Item

    src = vc_source()
    snap = vc_snapshot([("u-1", "vm", {})])
    snap.items.insert(1, Item("cluster", "domain-c1", {"name": "C-dup"}))
    run(src, snap)
    run(src, snap)
    assert Cluster.objects.filter(external_id="domain-c1").count() == 1


def test_odd_upstream_values_are_fitted_not_fatal(world):
    src = vc_source()
    long_name = "x" * 300
    stats = run(src, vc_snapshot([("u-long", long_name, {}), ("u-none", None, {}), ("u-ok", "ok-vm", {})]))
    assert stats["created"] == 3
    assert len(VirtualMachine.objects.get(uuid="u-long").name) == 128
    assert VirtualMachine.objects.get(uuid="u-none").name == "u-none"


def test_ipv6_zone_and_string_numbers_are_idempotent(world):
    src = vc_source()
    snap = vc_snapshot([("u-1", "vm", {}, {"ip": "fe80::250:56ff:fe8a:1%ens192", "cpu": "4", "memory_gb": "8"})])
    run(src, snap)
    assert run(src, snap)["updated"] == 0
    vm = VirtualMachine.objects.get(uuid="u-1")
    assert (vm.ip, vm.cpu, vm.memory_gb) == ("fe80::250:56ff:fe8a:1", 4, 8)


def test_unknown_power_state_keeps_the_stored_value(world):
    src = vc_source()
    run(src, vc_snapshot([("u-1", "vm", {})]))
    stats = run(src, vc_snapshot([("u-1", "vm", {}, {"power_state": None})]))
    assert stats["updated"] == 0
    assert VirtualMachine.objects.get(uuid="u-1").power_state == "on"


def test_items_whose_parent_is_missing_are_skipped_not_fatal(world):
    from apps.collect.collectors.base import Item

    src = aws_source()
    snap = cloud_snapshot([("i-1", "ok", {})])
    snap.items.append(Item("cloud_instance", "nowhere-1/i-2", {"name": "lost", "instance_id": "i-2"}, {}, "nowhere-1"))
    stats = run(src, snap)
    assert stats["created"] == 1 and stats["skipped"] == 1


def test_disabled_source_does_not_run_its_queued_job(world, monkeypatch):
    from apps.collect import runner

    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: None)
    src = aws_source()
    job, _ = runner.start_job(src)
    CollectSource.objects.filter(pk=src.pk).update(enabled=False)
    runner.run_job(job.pk)
    job.refresh_from_db()
    assert job.status == "cancelled" and "停用" in job.log and not ChangeRecord.objects.exists()


def test_a_superseded_attempt_cannot_write(world):
    """The reaper handed the job to another worker: the old attempt's reconcile must not commit."""
    from apps.collect.collectors.base import Superseded

    src = aws_source()
    job = Job.objects.create(source=src, status="running", attempts=1)
    stale_view = Job.objects.get(pk=job.pk)
    Job.objects.filter(pk=job.pk).update(attempts=2)  # someone else owns it now
    with pytest.raises(Superseded):
        Reconciler(src, stale_view).apply(cloud_snapshot([("i-1", "x", {})]))
    assert not CloudInstance.objects.filter(collected_by=src).exists()


def test_cancel_that_arrives_during_reconcile_is_honoured(world):
    from apps.collect.collectors.base import Cancelled

    src = aws_source()
    job = Job.objects.create(source=src, status="running", attempts=1, cancel_requested=True)
    with pytest.raises(Cancelled):
        Reconciler(src, job).apply(cloud_snapshot([("i-1", "x", {})]))
    assert not CloudInstance.objects.filter(collected_by=src).exists()


def test_claim_stops_a_job_already_out_of_attempts(world, monkeypatch):
    from apps.collect import runner

    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: None)
    job = Job.objects.create(source=aws_source(), status="pending", attempts=3)
    runner.run_job(job.pk)
    job.refresh_from_db()
    assert job.status == "failed" and job.attempts == 3


def test_vcenter_unclaimed_by_name_is_adopted_only_by_a_platform_source(world):
    VCenter.objects.create(name="vc-lab", host="old")
    src = vc_source("vc-lab")
    run(src, vc_snapshot([("u-1", "vm", {})]))
    src.refresh_from_db()
    assert src.vcenter.name == "vc-lab" and src.vcenter.host == "vcsim:8989"
