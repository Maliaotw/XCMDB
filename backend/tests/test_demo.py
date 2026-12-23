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
