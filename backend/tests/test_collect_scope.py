"""採集 × 業務線範圍: sources and jobs follow the source's node; changes follow the resource's node."""

import pytest

from apps.collect.models import ChangeRecord, CollectSource, Job, SourceKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def collect_world(world):
    platform = CollectSource.objects.create(name="platform-aws", kind=SourceKind.AWS)
    pay_src = CollectSource.objects.create(name="pay-aws", kind=SourceKind.AWS, node=world.pay)
    member_src = CollectSource.objects.create(name="member-aws", kind=SourceKind.AWS, node=world.member)
    jobs = {s.name: Job.objects.create(source=s, status="succeeded") for s in (platform, pay_src, member_src)}
    for res, src in ((world.pay_ec2, pay_src), (world.member_ec2, pay_src), (world.orphan_srv, platform)):
        ChangeRecord.objects.create(
            job=jobs[src.name],
            source=src,
            resource=res,
            resource_kind=res.kind,
            resource_name=res.name,
            action="created",
        )
    return world, platform, pay_src, member_src, jobs


def names(res):
    def label(r):
        return r.get("resource_name") or r.get("name") or r.get("source_name")

    return {label(r) for r in res.json()["results"]}


def test_ops_sees_only_its_lines_sources_and_jobs(api, collect_world):
    world, *_ = collect_world
    ops = api(world.users.ops_pay)
    assert names(ops.get("/api/v1/collect-sources")) == {"pay-aws"}
    assert names(ops.get("/api/v1/jobs")) == {"pay-aws"}


def test_root_viewer_sees_all_sources_including_platform(api, collect_world):
    world, *_ = collect_world
    assert names(api(world.users.viewer).get("/api/v1/collect-sources")) == {"platform-aws", "pay-aws", "member-aws"}


def test_out_of_scope_source_and_job_are_404(api, collect_world):
    world, platform, _pay, member_src, jobs = collect_world
    ops = api(world.users.ops_pay)
    for url in (
        f"/api/v1/collect-sources/{member_src.pk}",
        f"/api/v1/collect-sources/{platform.pk}",
        f"/api/v1/jobs/{jobs['member-aws'].pk}",
    ):
        assert ops.get(url).status_code == 404, url
    assert ops.post(f"/api/v1/collect-sources/{member_src.pk}/run").status_code == 404
    assert ops.post(f"/api/v1/jobs/{jobs['member-aws'].pk}/cancel").status_code == 404


def test_ops_can_run_its_own_lines_source(api, collect_world, monkeypatch):
    from apps.collect import runner

    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: None)
    world, _platform, pay_src, *_ = collect_world
    Job.objects.filter(source=pay_src).delete()
    assert api(world.users.ops_pay).post(f"/api/v1/collect-sources/{pay_src.pk}/run").status_code == 202


def test_changes_follow_the_resource_not_the_source(api, collect_world):
    """pay-aws reported a member resource: pay ops must not see that change."""
    world, *_ = collect_world
    assert names(api(world.users.ops_pay).get("/api/v1/changes")) == {"pay-ec2"}
    assert names(api(world.users.viewer).get("/api/v1/changes")) == {"pay-ec2", "member-ec2", "orphan-srv"}


def test_change_visibility_moves_with_the_resource(api, collect_world):
    world, *_ = collect_world
    world.member_ec2.node = world.pay_stg
    world.member_ec2.save()
    assert "member-ec2" in names(api(world.users.ops_pay).get("/api/v1/changes"))


def test_ops_cannot_create_a_platform_source_or_one_in_another_line(api, collect_world):
    world, *_ = collect_world
    ops = api(world.users.ops_pay)
    body = {"name": "x", "kind": "aws"}
    assert ops.post("/api/v1/collect-sources", body, format="json").status_code == 403  # ops lacks collect.change


def test_attribution_rules_change_needs_root(api, collect_world):
    world, *_ = collect_world
    body = {"match": "name_prefix", "value": "pay-", "node": world.pay_prod.pk}
    assert api(world.users.ops_pay).post("/api/v1/attribution-rules", body, format="json").status_code == 403
    assert api(world.users.admin).post("/api/v1/attribution-rules", body, format="json").status_code == 201
    tag_without_key = {"match": "tag", "value": "x", "node": world.pay_prod.pk}
    assert api(world.users.admin).post("/api/v1/attribution-rules", tag_without_key, format="json").status_code == 400
