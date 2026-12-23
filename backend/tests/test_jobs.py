"""任務中心: start, run, retry ×3 with reasons, cancel, reap dead workers, schedule, and the API."""

from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.collect import runner
from apps.collect.collectors.base import CollectError
from apps.collect.models import ChangeRecord, CollectSource, Job, JobStatus, SourceKind

from .collect_helpers import PAY_TAGS, aws_source, cloud_snapshot

pytestmark = pytest.mark.django_db


class FakeCollector:
    """Plays an upstream: returns `snapshot`, or raises the next item of `failures`."""

    snapshot = None
    failures: list = []
    on_collect = None

    def __init__(self, source, credentials, progress):
        self.progress = progress

    def collect(self):
        if FakeCollector.on_collect:
            FakeCollector.on_collect(self.progress)
        if FakeCollector.failures:
            raise FakeCollector.failures.pop(0)
        return FakeCollector.snapshot


@pytest.fixture
def fake(monkeypatch, settings):
    settings.COLLECT_RETRY_BACKOFF = [0]
    FakeCollector.snapshot = cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS), ("i-2", "misc", {})])
    FakeCollector.failures = []
    FakeCollector.on_collect = None
    monkeypatch.setattr(runner, "get_collector", lambda kind: FakeCollector)
    sent = []
    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: sent.append((job.pk, countdown)))
    return sent


def run_until_settled(job, sent):
    """Drain the fake queue like a worker would."""
    runner.run_job(job.pk)
    while sent:
        job_id, _ = sent.pop(0)
        runner.run_job(job_id)
    job.refresh_from_db()
    return job


def test_successful_run_records_stats_and_changes(world, fake):
    src = aws_source()
    job, created = runner.start_job(src, world.users.admin)
    assert created and fake == [(job.pk, 0)]
    fake.clear()
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.SUCCEEDED and job.progress == 100 and job.attempts == 1
    assert job.stats["created"] == 2 and job.stats["assigned"] == 1
    assert ChangeRecord.objects.filter(job=job).count() == 2
    assert "pay-web-1" not in job.log, "job log carries counts, never resource names"


def test_failure_is_retried_three_times_with_each_reason_then_failed(world, fake):
    FakeCollector.failures = [CollectError(f"連線逾時 #{n}") for n in (1, 2, 3)]
    job, _ = runner.start_job(aws_source())
    fake.clear()
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.FAILED and job.attempts == 3
    assert job.error == "連線逾時 #3"
    for n in (1, 2, 3):
        assert f"第 {n} 次失敗：連線逾時 #{n}" in job.log
    assert "不再重試" in job.log
    assert not ChangeRecord.objects.exists()


def test_transient_failure_then_success(world, fake):
    FakeCollector.failures = [CollectError("503")]
    job, _ = runner.start_job(aws_source())
    fake.clear()
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.SUCCEEDED and job.attempts == 2 and job.error == ""


def test_a_crash_in_our_code_is_retried_too_and_keeps_its_type(world, fake):
    FakeCollector.failures = [KeyError("boom")] * 3
    job, _ = runner.start_job(aws_source())
    fake.clear()
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.FAILED and job.error.startswith("KeyError")


def test_failed_reconcile_writes_nothing(world, fake):
    src = aws_source()
    FakeCollector.snapshot = cloud_snapshot([(f"i-{n}", f"n{n}", {}) for n in range(6)])
    run_until_settled(runner.start_job(src)[0], fake)
    FakeCollector.snapshot = cloud_snapshot([])
    job = run_until_settled(runner.start_job(src)[0], fake)
    assert job.status == JobStatus.FAILED and "沒有採到任何" in job.error
    assert ChangeRecord.objects.filter(action="gone").count() == 0


def test_only_one_active_job_per_source(world, fake):
    src = aws_source()
    first, created1 = runner.start_job(src)
    second, created2 = runner.start_job(src)
    assert created1 and not created2 and first.pk == second.pk


def test_database_refuses_a_second_active_job(world):
    src = aws_source()
    Job.objects.create(source=src)
    with pytest.raises(IntegrityError), transaction.atomic():
        Job.objects.create(source=src, status=JobStatus.RUNNING)


def test_duplicate_or_late_message_is_a_no_op(world, fake):
    job, _ = runner.start_job(aws_source())
    fake.clear()
    run_until_settled(job, fake)
    runner.run_job(job.pk)  # the broker redelivers after the worker already finished
    job.refresh_from_db()
    assert job.attempts == 1 and ChangeRecord.objects.count() == 2


def test_cancel_pending_job(world, fake):
    job, _ = runner.start_job(aws_source())
    runner.request_cancel(job)
    job.refresh_from_db()
    assert job.status == JobStatus.CANCELLED
    runner.run_job(job.pk)
    job.refresh_from_db()
    assert job.status == JobStatus.CANCELLED and job.attempts == 0


def test_cancel_running_job_stops_before_writing(world, fake):
    job, _ = runner.start_job(aws_source())
    fake.clear()

    def cancel_midway(progress):
        runner.request_cancel(Job.objects.get(pk=job.pk))
        progress(50, "still going")

    FakeCollector.on_collect = cancel_midway
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.CANCELLED
    assert not ChangeRecord.objects.exists()


def test_reaper_requeues_a_job_whose_worker_died(world, fake):
    job, _ = runner.start_job(aws_source())
    fake.clear()
    Job.objects.filter(pk=job.pk).update(
        status=JobStatus.RUNNING, attempts=1, heartbeat_at=timezone.now() - timedelta(minutes=10)
    )
    assert runner.reap_stale(60) == 1
    job.refresh_from_db()
    assert job.status == JobStatus.PENDING and "worker 中斷" in job.log and fake == [(job.pk, 0)]
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.SUCCEEDED and job.attempts == 2


def test_reaper_fails_a_job_out_of_attempts(world, fake):
    job, _ = runner.start_job(aws_source())
    Job.objects.filter(pk=job.pk).update(
        status=JobStatus.RUNNING, attempts=3, heartbeat_at=timezone.now() - timedelta(minutes=10)
    )
    runner.reap_stale(60)
    job.refresh_from_db()
    assert job.status == JobStatus.FAILED and "worker 中斷" in job.error


def test_reaper_leaves_live_jobs_alone(world, fake):
    job, _ = runner.start_job(aws_source())
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RUNNING, attempts=1, heartbeat_at=timezone.now())
    assert runner.reap_stale(60) == 0


def test_scheduler_starts_due_sources_only(world, fake):
    due = aws_source("due", interval_minutes=30)
    aws_source("manual-only")
    fresh = aws_source("fresh", interval_minutes=30)
    Job.objects.create(source=fresh, status=JobStatus.SUCCEEDED)
    old = Job.objects.create(source=due, status=JobStatus.SUCCEEDED)
    Job.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=1))
    assert runner.schedule_due() == 1
    assert Job.objects.filter(source=due, status=JobStatus.PENDING, trigger="schedule").exists()


def test_credentials_come_from_the_environment(monkeypatch):
    from apps.collect.collectors.base import Credentials

    monkeypatch.setenv("XCMDB_T_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("XCMDB_T_ACCESS_KEY_SECRET", "s")
    c = Credentials.from_env("XCMDB_T")
    assert c.access_key_id == "AKIDEXAMPLE" and c.access_key_secret == "s" and c.username == ""


# ------------------------------------------------------------------------------------- API
def test_run_endpoint_returns_202_then_409_with_the_same_job(world, api, fake):
    src = aws_source()
    res = api(world.users.admin).post(f"/api/v1/collect-sources/{src.pk}/run")
    assert res.status_code == 202 and res.json()["status"] == "pending"
    again = api(world.users.admin).post(f"/api/v1/collect-sources/{src.pk}/run")
    assert again.status_code == 409 and again.json()["id"] == res.json()["id"]


def test_disabled_source_cannot_run(world, api, fake):
    src = aws_source(enabled=False)
    assert api(world.users.admin).post(f"/api/v1/collect-sources/{src.pk}/run").status_code == 409


def test_viewer_sees_sources_and_jobs_but_cannot_run_or_cancel(world, api, fake):
    src = aws_source()
    job, _ = runner.start_job(src)
    viewer = api(world.users.viewer)
    assert viewer.get("/api/v1/collect-sources").json()["count"] == 1
    assert viewer.get(f"/api/v1/jobs/{job.pk}").status_code == 200
    assert viewer.post(f"/api/v1/collect-sources/{src.pk}/run").status_code == 403
    assert viewer.post(f"/api/v1/jobs/{job.pk}/cancel").status_code == 403


def test_job_detail_has_log_and_cancel_works_through_the_api(world, api, fake):
    job, _ = runner.start_job(aws_source(), world.users.admin)
    admin = api(world.users.admin)
    body = admin.get(f"/api/v1/jobs/{job.pk}").json()
    assert "建立任務" in body["log"] and body["requested_by_name"] == "admin"
    assert admin.post(f"/api/v1/jobs/{job.pk}/cancel").json()["status"] == "cancelled"


def test_config_must_not_hold_credentials(world, api):
    res = api(world.users.admin).post(
        "/api/v1/collect-sources",
        {"name": "x", "kind": "aws", "config": {"aws_secret_access_key": "abc"}},
        format="json",
    )
    assert res.status_code == 400 and "憑證" in str(res.json())


def test_admin_can_create_a_source(world, api):
    res = api(world.users.admin).post(
        "/api/v1/collect-sources",
        {
            "name": "new-aws",
            "kind": "aws",
            "endpoint": "http://moto:5000",
            "credential_env": "XCMDB_MOTO",
            "config": {"regions": ["ap-northeast-1"]},
        },
        format="json",
    )
    assert res.status_code == 201, res.json()
    assert CollectSource.objects.get(name="new-aws").kind == SourceKind.AWS


def test_reap_jobs_command_runs_once(world, fake, capsys):
    from django.core.management import call_command

    job, _ = runner.start_job(aws_source())
    Job.objects.filter(pk=job.pk).update(
        status=JobStatus.RUNNING, attempts=1, heartbeat_at=timezone.now() - timedelta(hours=1)
    )
    call_command("reap_jobs")
    job.refresh_from_db()
    assert job.status == JobStatus.PENDING
    assert "1 job(s) reaped" in capsys.readouterr().out


def test_config_error_fails_on_the_first_attempt(world, fake):
    from apps.collect.collectors.base import ConfigError

    FakeCollector.failures = [ConfigError("帳號裡沒有這些 Region：xx-1")]
    job, _ = runner.start_job(aws_source())
    fake.clear()
    job = run_until_settled(job, fake)
    assert job.status == JobStatus.FAILED and job.attempts == 1
    assert "設定問題" in job.log
