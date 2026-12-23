"""The public demo (DEMO_LITE, phase 6): replayed collection, simulated agents, reset, one origin."""

from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.agents.models import Agent, LoadSample
from apps.collect import runner
from apps.collect.models import ChangeRecord, CollectSource, Job, JobStatus, JobTrigger
from apps.configmgmt.models import ConfigRun
from apps.demo import services
from apps.demo.models import DemoState
from apps.inventory.models import ManagedState, Resource


def lite():
    return override_settings(DEMO_LITE=True, CONFIG_EXECUTOR="demo-sim", AGENT_CREDENTIALS_DIR="")


class Forward:
    """A requests.Session stand-in that sends the simulator's signed reports through the real view."""

    def __init__(self):
        self.client = APIClient()

    def post(self, url, data, headers, timeout):
        meta = {f"HTTP_{k.upper().replace('-', '_')}": v for k, v in headers.items() if k.lower() != "content-type"}
        r = self.client.post(urlparse(url).path, data=data, content_type="application/json", **meta)
        return SimpleNamespace(status_code=r.status_code, text=r.content.decode())


def _run(source):
    job = Job.objects.create(source=source, trigger=JobTrigger.MANUAL)
    runner.run_job(job.pk)
    job.refresh_from_db()
    return job


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    """The demo runs its baseline in-process; the Celery messages it would also send go nowhere here
    (CI has no Redis). A runner claims under a lock, so in the real demo those messages are no-ops."""
    from apps.configmgmt import runner as config_runner
    from apps.provision import runner as provision_runner

    for module in (runner, config_runner, provision_runner):
        monkeypatch.setattr(module, "enqueue", lambda *_a, **_k: None)


@pytest.fixture
def demo(db):
    with lite():
        services.reset()
        yield DemoState.get()


@pytest.mark.django_db(transaction=True)
def test_reset_seeds_collects_once_per_source_and_pushes_the_config_baseline(demo):
    assert demo.last_reset_at is not None
    for source in CollectSource.objects.all():
        assert list(source.jobs.values_list("status", flat=True)) == [JobStatus.SUCCEEDED], source.name
    run = ConfigRun.objects.get()
    assert run.status == "succeeded" and run.executor == "sim"
    # every agent but the two seeded as 失聯 is simulated, the 5 fake hosts' included (no containers here)
    lost = set(Agent.objects.filter(resource__managed_state=ManagedState.LOST).values_list("key_id", flat=True))
    assert len(lost) == 2
    assert {a["key_id"] for a in demo.sim_agents} == set(
        Agent.objects.exclude(key_id__in=lost).values_list("key_id", flat=True)
    )
    assert len(demo.sim_agents) == 38
    assert all("secret" not in a for a in demo.sim_agents)  # derived from AGENT_MASTER_KEY, never stored


@pytest.mark.django_db(transaction=True)
def test_the_config_hosts_survive_a_restart_so_v2_still_diffs_against_v1(demo):
    from apps.accounts.models import User
    from apps.configmgmt import runner as config_runner
    from apps.configmgmt import services as config
    from apps.configmgmt.executors import SimExecutor
    from apps.configmgmt.models import RunMode, TemplateVersion
    from apps.org.models import BusinessNode

    SimExecutor.reset()  # what a container restart does to the in-memory hosts
    with lite():
        run = config.create_run(
            version=TemplateVersion.objects.get(template__code="nginx-site", number=2),
            node=BusinessNode.objects.get(code="staging", parent__code="pay-api"),
            mode=RunMode.CHECK,
            user=User.objects.get(username="ops"),
        )
        config_runner.run(run.pk)
    hosts = list(run.hosts.all())
    assert [h.status for h in hosts] == ["changed", "changed"]
    assert all("+    gzip on;" in h.diff and "@@ -0,0 " not in h.diff for h in hosts)  # v1 → v2, not "all new"


@pytest.mark.django_db(transaction=True)
def test_the_visitors_collect_shows_the_recorded_drift_once_then_nothing(demo):
    with lite():
        aws = CollectSource.objects.get(kind="aws")
        first = _run(aws)
        assert first.status == JobStatus.SUCCEEDED
        assert first.stats["created"] >= 1 and first.stats["gone"] >= 1, (
            first.stats
        )  # member-api-tokyo-02 / tmp-tokyo-01
        assert Resource.objects.filter(name="member-api-tokyo-02", node__code="prod").exists()
        changes = ChangeRecord.objects.count()
        again = _run(aws)
        assert again.status == JobStatus.SUCCEEDED
        assert again.stats.get("created", 0) == again.stats.get("gone", 0) == again.stats.get("updated", 0) == 0
        assert ChangeRecord.objects.count() == changes  # idempotent: same snapshot, no new records


@pytest.mark.django_db(transaction=True)
def test_simulated_agents_report_through_the_signed_endpoint_and_lost_ones_stay_lost(demo):
    with lite():
        before = LoadSample.objects.count()
        result = services.tick(session=Forward())
        assert result == {"ok": 38, "failed": 0}
        assert LoadSample.objects.count() == before + 38
        lost = Agent.objects.filter(resource__managed_state=ManagedState.LOST)
        assert lost.count() == 2
        assert all(a.last_seen_at < timezone.now() - timedelta(hours=2) for a in lost)


@pytest.mark.django_db(transaction=True)
def test_a_revoked_agent_gets_no_more_reports(demo):
    with lite():
        agent = Agent.objects.get(key_id=demo.sim_agents[0]["key_id"])
        Agent.objects.filter(pk=agent.pk).update(revoked_at=timezone.now())
        assert services.tick(session=Forward()) == {"ok": 37, "failed": 0}


@pytest.mark.django_db(transaction=True)
def test_boot_resets_only_when_the_data_is_stale(demo, monkeypatch):
    monkeypatch.setattr(services, "tick", lambda **_: {"ok": 0, "failed": 0})
    with lite():
        stamp = DemoState.get().last_reset_at
        assert services.boot()["reset"] is False
        assert DemoState.get().last_reset_at == stamp
        DemoState.objects.filter(pk=1).update(last_reset_at=timezone.now() - timedelta(hours=21))
        assert services.boot()["reset"] is True
        assert DemoState.get().last_reset_at > stamp


@pytest.mark.django_db(transaction=True)
def test_boot_requeues_a_job_its_dead_container_left_running(demo, monkeypatch):
    monkeypatch.setattr(services, "tick", lambda **_: {"ok": 0, "failed": 0})
    with lite():
        job = Job.objects.create(
            source=CollectSource.objects.get(kind="aws"),
            status=JobStatus.RUNNING,
            attempts=1,
            heartbeat_at=timezone.now() - timedelta(minutes=10),
        )
        assert services.boot()["reaped"]["jobs"] == 1
        job.refresh_from_db()
        assert job.status == JobStatus.PENDING


@pytest.mark.django_db
def test_the_demo_never_builds_in_a_vcenter(world):
    from apps.provision.provisioners import provisioner_for

    req = SimpleNamespace(cluster=SimpleNamespace(external_id="domain-c1", vcenter_id=1))
    with lite():
        kind, _, source = provisioner_for(req, lambda _m: None)
    assert (kind, source) == ("sim", None)


@pytest.mark.django_db
def test_readyz_checks_the_database_and_reports_the_demo(client):
    assert client.get("/api/readyz").json() == {"status": "ok", "demo": False}
    with lite():
        DemoState.objects.create(pk=1, last_reset_at=timezone.now())
        body = client.get("/api/readyz").json()
    assert body["demo"] is True and body["last_reset_at"]


def test_spa_index_is_served_for_app_paths_and_never_cached(tmp_path, rf):
    from config.urls import spa_index

    (tmp_path / "index.html").write_text("<title>XCMDB</title>", encoding="utf-8")
    with override_settings(DEMO_SPA_DIR=str(tmp_path)):
        resp = spa_index(rf.get("/racks/1"))
    assert resp.status_code == 200 and resp["Cache-Control"] == "no-cache"
    assert b"<title>XCMDB</title>" in b"".join(resp.streaming_content)


@pytest.mark.django_db
def test_demo_logins_use_the_cheap_hasher(db):
    from django.contrib.auth.hashers import check_password, make_password

    with override_settings(
        PASSWORD_HASHERS=["core.hashers.DemoPBKDF2PasswordHasher", "django.contrib.auth.hashers.PBKDF2PasswordHasher"]
    ):
        encoded = make_password("xcmdb-demo")
        assert encoded.startswith("pbkdf2_sha256_demo$20000$")
        assert check_password("xcmdb-demo", encoded)


# --- review findings (phase 6) ---------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_reset_finishes_when_a_visitor_collects_during_the_baseline(demo, monkeypatch):
    """Review: a visitor's 立即採集 between the seed and that source's baseline hit the one-active-job
    rule, the reset raised before saving the agent list, and the simulator reported for deleted agents."""
    real_run = runner.run_job
    raced = {}

    def run_job(job_id):
        if not raced:
            raced["job"] = runner.start_job(CollectSource.objects.get(kind="vcenter"))[0]  # the visitor's click
        real_run(job_id)

    monkeypatch.setattr(runner, "run_job", run_job)
    with lite():
        result = services.reset()
    assert result["baseline"]["vcenter"] == f"visitor's job #{raced['job'].pk}"
    assert result["baseline"]["config"] == "succeeded"
    keys = {a["key_id"] for a in DemoState.get().sim_agents}
    assert len(keys) == 38 and Agent.objects.filter(key_id__in=keys).count() == 38


@pytest.mark.django_db(transaction=True)
def test_rows_whose_message_was_lost_are_sent_again(demo, monkeypatch):
    """Review: the free Redis forgets queued messages on a restart; pending rows stayed stuck and the
    one-active-job rule then blocked every later 立即採集 of that source."""
    from apps.configmgmt import runner as config_runner
    from apps.configmgmt.models import RunStatus
    from apps.provision import runner as provision_runner
    from apps.provision.models import RequestStatus, VMRequest

    sent = []
    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: sent.append(("job", job.pk)))
    monkeypatch.setattr(config_runner, "enqueue", lambda run, countdown=0: sent.append(("run", run.pk)))
    monkeypatch.setattr(provision_runner, "enqueue", lambda req, countdown=0: sent.append(("vm", req.pk)))
    old = timezone.now() - timedelta(hours=6)
    job = Job.objects.create(source=CollectSource.objects.get(kind="aws"), status=JobStatus.PENDING)
    Job.objects.filter(pk=job.pk).update(created_at=old)
    run = ConfigRun.objects.get()
    ConfigRun.objects.filter(pk=run.pk).update(status=RunStatus.QUEUED, running=False, created_at=old)
    req = VMRequest.objects.order_by("pk").first()
    VMRequest.objects.filter(pk=req.pk).update(status=RequestStatus.PROVISIONING, running=False, created_at=old)
    with lite():
        assert services.requeue_orphans() == {"jobs": 1, "config_runs": 1, "vm_requests": 1}
    assert sorted(sent) == sorted([("job", job.pk), ("run", run.pk), ("vm", req.pk)])


@pytest.mark.django_db(transaction=True)
def test_heal_resets_when_a_visitor_removed_the_demo_accounts_rights(demo):
    """Review: admin could delete every demo role binding; every later visitor got an empty app, and a
    restart didn't help until the data was 20 hours old."""
    from apps.rbac.models import RoleBinding

    RoleBinding.objects.filter(user__username__in=["admin", "ops", "viewer"]).delete()
    with lite():
        assert services.heal_reason().startswith("示範帳號")
        assert services.heal()["reset"] is True
        assert services.heal_reason() == ""
    assert RoleBinding.objects.filter(user__username="admin", role__code="admin").exists()


@pytest.mark.django_db(transaction=True)
def test_heal_resets_when_most_simulated_agents_were_revoked(demo):
    keys = [a["key_id"] for a in demo.sim_agents]
    Agent.objects.filter(key_id__in=keys[:30]).update(revoked_at=timezone.now())
    with lite():
        assert "模擬 agent" in services.heal_reason()


@pytest.mark.django_db(transaction=True)
def test_reset_clears_the_append_only_audit_log(demo):
    """Review: audit rows can't be deleted, so what visitors wrote piled up on the free database for good."""
    from apps.audit import services as audit
    from apps.audit.models import AuditLog

    for i in range(5):
        audit.record(None, audit.AuditAction.CREATE, target_type="x", target_id=i, system=True)
    with lite():
        services.reset()
    assert not AuditLog.objects.filter(target_type="x").exists()


@pytest.mark.django_db
def test_a_huge_field_value_is_clipped_in_the_audit_log():
    from apps.audit import services as audit

    row = audit.record(
        None,
        audit.AuditAction.CREATE,
        target_type="configtemplate",
        changes=[{"field": "description", "old": None, "new": "x" * 2_400_000}],
        system=True,
    )
    assert len(row.changes[0]["new"]) < 2100 and row.changes[0]["new"].endswith("（共 2400000 字）")


@pytest.mark.django_db
def test_the_demo_counts_the_user_rate_per_account_and_address(rf):
    """Review: everyone shares 3 accounts, so a per-account counter let one script lock everyone out."""
    from core.throttling import UserIpRateThrottle

    user = SimpleNamespace(pk=7, is_authenticated=True)
    keys = set()
    for ip in ("203.0.113.1", "203.0.113.2"):
        req = rf.get("/api/v1/resources", REMOTE_ADDR=ip)
        req.user = user
        keys.add(UserIpRateThrottle().get_cache_key(req, None))
    assert len(keys) == 2
