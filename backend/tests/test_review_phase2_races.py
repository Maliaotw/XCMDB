"""rev-2's runner races, with real threads and real transactions (slow but the only honest test)."""

import threading
import time

import pytest
from django.db import IntegrityError, connection

from apps.collect import runner
from apps.collect.models import Job, JobStatus
from apps.collect.reconcile import Reconciler

from .collect_helpers import aws_source, cloud_snapshot

pytestmark = pytest.mark.django_db(transaction=True)


class Upstream:
    def __init__(self, source, credentials, progress):
        pass

    def collect(self):
        return cloud_snapshot([("i-1", "a", {}), ("i-2", "b", {})])


def test_slow_reconcile_with_a_reaper_and_a_second_worker_succeeds_once(monkeypatch, settings):
    """Reconcile takes 3 s, stale = 2 s, a reaper loop and two workers: the heartbeat thread and the
    job-row lock keep the run owned; no deadlock, one attempt, one set of rows."""
    settings.COLLECT_RETRY_BACKOFF = [0]
    settings.COLLECT_STALE_SECONDS = 2
    monkeypatch.setattr(runner, "get_collector", lambda kind: Upstream)
    queue: list[int] = []
    monkeypatch.setattr(runner, "enqueue", lambda job, countdown=0: queue.append(job.pk))
    orig = Reconciler._structure

    def slow(self, snap):
        time.sleep(3)
        return orig(self, snap)

    monkeypatch.setattr(Reconciler, "_structure", slow)
    job, _ = runner.start_job(aws_source())
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            if queue:
                runner.run_job(queue.pop(0))
            time.sleep(0.05)
        connection.close()

    def reaper():
        while not stop.is_set():
            runner.reap_stale(stale_seconds=2)
            time.sleep(0.3)
        connection.close()

    threads = [threading.Thread(target=f) for f in (worker, worker, reaper)]
    for t in threads:
        t.start()
    deadline = time.time() + 30
    while time.time() < deadline:
        job.refresh_from_db()
        if job.status in (JobStatus.SUCCEEDED, JobStatus.FAILED):
            break
        time.sleep(0.2)
    stop.set()
    for t in threads:
        t.join(15)
    job.refresh_from_db()
    from apps.cloud.models import CloudInstance

    assert job.status == JobStatus.SUCCEEDED and job.attempts == 1, job.log
    assert "deadlock" not in job.log and "worker 中斷" not in job.log
    assert CloudInstance.objects.count() == 2


def test_start_job_on_a_deleted_source_raises_instead_of_recursing():
    from apps.collect.models import CollectSource

    src = aws_source()
    CollectSource.objects.filter(pk=src.pk).delete()
    with pytest.raises(IntegrityError):
        runner.start_job(src)
    assert not Job.objects.exists()
