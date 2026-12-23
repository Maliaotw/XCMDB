"""任務中心：start, run, retry, cancel and reap collection jobs.

State lives in the `Job` row, not in Celery: the broker only carries "run job 42". So a job can
be retried, cancelled or re-queued by anything that can update a row, and a duplicate or late
message is harmless — `run_job` claims the row under a lock and does nothing unless it is 排隊中.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import F, Value
from django.db.models.functions import Concat
from django.utils import timezone

from .collectors import CollectError, Credentials, get_collector
from .collectors.base import Cancelled, Superseded
from .models import ACTIVE_STATUSES, CollectSource, Job, JobStatus, JobTrigger
from .reconcile import Reconciler

log = logging.getLogger(__name__)


ITEM_LABEL = {
    "cluster": "叢集",
    "hypervisor": "ESXi",
    "vm": "VM",
    "server": "伺服器",
    "region": "Region",
    "vpc": "VPC",
    "cloud_instance": "雲主機",
    "cloud_database": "雲資料庫",
}
STAT_LABEL = {
    "created": "新增",
    "updated": "更新",
    "gone": "消失",
    "restored": "重新出現",
    "assigned": "自動歸屬",
    "unchanged": "沒變",
    "skipped": "略過",
}


def _line(message: str) -> str:
    return f"{timezone.localtime():%H:%M:%S} {message}\n"


def append_log(job_id: int, message: str, **fields) -> None:
    Job.objects.filter(pk=job_id).update(log=Concat(F("log"), Value(_line(message))), **fields)


def enqueue(job: Job, countdown: int = 0) -> None:
    """Send the Celery message after the surrounding transaction commits (never for a rolled-back job)."""

    def send():
        from .tasks import run_job_task

        result = run_job_task.apply_async((job.pk,), countdown=countdown)
        Job.objects.filter(pk=job.pk).update(task_id=result.id or "")

    transaction.on_commit(send)


def start_job(
    source: CollectSource, user=None, trigger: str = JobTrigger.MANUAL, _retried: bool = False
) -> tuple[Job, bool]:
    """(job, created). If the source already has an active job, that job is returned instead."""
    try:
        with transaction.atomic():
            job = Job.objects.create(
                source=source,
                trigger=trigger,
                requested_by=user if user is not None and user.is_authenticated else None,
                log=_line(f"建立任務（{JobTrigger(trigger).label}）"),
            )
    except IntegrityError:
        existing = Job.objects.filter(source=source, status__in=ACTIVE_STATUSES).first()
        if existing is not None:
            return existing, False
        if _retried:  # not the one-active-job race (e.g. the source was just deleted): don't loop
            raise
        return start_job(source, user, trigger, _retried=True)  # it finished between insert and read
    enqueue(job)
    return job, True


class _Heartbeat(threading.Thread):
    """Beats the job's heartbeat from its own thread (own DB connection, own transaction), so a
    long collect or a long reconcile transaction never looks like a dead worker to the reaper."""

    def __init__(self, job: Job):
        super().__init__(daemon=True, name=f"heartbeat-job-{job.pk}")
        self.job_id, self.attempt = job.pk, job.attempts
        self.interval = max(1.0, settings.COLLECT_STALE_SECONDS / 4)
        self.stopped = threading.Event()

    def run(self):
        try:
            while not self.stopped.wait(self.interval):
                try:
                    Job.objects.filter(pk=self.job_id, status=JobStatus.RUNNING, attempts=self.attempt).update(
                        heartbeat_at=timezone.now()
                    )
                except Exception:  # one DB hiccup must not end the heartbeat (the reaper would re-queue a live job)
                    log.warning("heartbeat for job %s failed once; retrying", self.job_id, exc_info=True)
                    connection.close()
        finally:
            connection.close()

    def stop(self):
        self.stopped.set()
        self.join(timeout=5)


class _Progress:
    """Beats the heartbeat, records progress and turns a cancel request into `Cancelled`."""

    def __init__(self, job: Job):
        self.job_id = job.pk

    def __call__(self, percent: int, message: str) -> None:
        percent = max(0, min(int(percent), 99))
        Job.objects.filter(pk=self.job_id).update(progress=percent, heartbeat_at=timezone.now())
        if Job.objects.filter(pk=self.job_id, cancel_requested=True).exists():
            raise Cancelled()


def _claim(job_id: int) -> Job | None:
    with transaction.atomic():
        # Lock only the job row: locking the joined source too would wait on (and deadlock with)
        # a reconcile of the same source that holds it.
        job = Job.objects.select_for_update(of=("self",)).select_related("source").filter(pk=job_id).first()
        if job is None or job.status != JobStatus.PENDING:
            return None  # finished, cancelled, or already claimed by another worker
        now = timezone.now()
        stop = None
        if job.cancel_requested:
            stop = (JobStatus.CANCELLED, "開始前已取消")
        elif not job.source.enabled:
            stop = (JobStatus.CANCELLED, "來源已停用，不執行")
        elif job.attempts >= job.max_attempts:
            stop = (JobStatus.FAILED, f"已執行 {job.attempts} 次，不再重試")
        if stop is not None:
            job.status, job.finished_at = stop[0], now
            job.log += _line(stop[1])
            job.save(update_fields=["status", "finished_at", "log"])
            return None
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.started_at = job.started_at or now
        job.heartbeat_at = now
        job.progress = 5
        job.error = ""
        job.log += _line(f"第 {job.attempts} 次執行開始")
        job.save(update_fields=["status", "attempts", "started_at", "heartbeat_at", "progress", "error", "log"])
        return job


def _current(job: Job):
    """This attempt still owns the job (fencing: the reaper may have handed it to another worker)."""
    return Job.objects.filter(pk=job.pk, status=JobStatus.RUNNING, attempts=job.attempts)


def _finish(job: Job, status: str, message: str, **fields) -> bool:
    return bool(
        _current(job).update(
            log=Concat(F("log"), Value(_line(message))), status=status, finished_at=timezone.now(), **fields
        )
    )


def run_job(job_id: int) -> None:
    job = _claim(job_id)
    if job is None:
        return
    source = job.source
    progress = _Progress(job)
    heartbeat = _Heartbeat(job)
    heartbeat.start()
    try:
        delay = int(source.config.get("debug_delay_seconds") or 0) if settings.COLLECT_ALLOW_DEBUG_DELAY else 0
        for i in range(delay):
            progress(5 + i * 10 // max(delay, 1), "等待（測試用延遲）")
            time.sleep(1)
        collector = get_collector(source.kind)(source, Credentials.from_env(source.credential_env), progress)
        snapshot_at = timezone.now()
        snap = collector.collect()
        counts = "、".join(f"{ITEM_LABEL.get(k, k)} {v}" for k, v in snap.counts().items()) or "沒有資料"
        append_log(job.pk, f"採集完成：{counts}")
        progress(90, "對帳")
        stats = Reconciler(source, job, snapshot_at=snapshot_at).apply(snap)
        summary = "、".join(f"{STAT_LABEL.get(k, k)} {v}" for k, v in stats.items())
        _finish(job, JobStatus.SUCCEEDED, f"對帳完成：{summary}", progress=100, stats=stats)
    except Cancelled:
        _finish(job, JobStatus.CANCELLED, "已取消（還沒寫入任何變更）")
    except Superseded:
        log.warning("collect job %s attempt %s was superseded; its result was discarded", job.pk, job.attempts)
    except Exception as exc:  # every failure is retried up to max_attempts, with its reason kept
        reason = str(exc) if isinstance(exc, CollectError) else f"{exc.__class__.__name__}: {exc}"
        if not isinstance(exc, CollectError):
            log.exception("collect job %s crashed", job.pk)
        _retry_or_fail(job, reason, retryable=getattr(exc, "retryable", True))
    finally:
        heartbeat.stop()


def _retry_or_fail(job: Job, reason: str, retryable: bool = True) -> None:
    if not retryable:
        _finish(job, JobStatus.FAILED, f"失敗：{reason}；這是設定問題，重試也不會好，請修改來源後再跑", error=reason)
    elif job.attempts < job.max_attempts:
        backoff = settings.COLLECT_RETRY_BACKOFF
        countdown = backoff[min(job.attempts - 1, len(backoff) - 1)] if backoff else 0
        with transaction.atomic():
            moved = _current(job).update(
                log=Concat(F("log"), Value(_line(f"第 {job.attempts} 次失敗：{reason}；{countdown} 秒後重試"))),
                status=JobStatus.PENDING,
                error=reason,
            )
            if moved:
                enqueue(job, countdown=countdown)
    else:
        _finish(job, JobStatus.FAILED, f"第 {job.attempts} 次失敗：{reason}；不再重試", error=reason)


def request_cancel(job: Job) -> Job:
    with transaction.atomic():
        job = Job.objects.select_for_update().get(pk=job.pk)
        if job.status == JobStatus.PENDING:
            job.status, job.finished_at = JobStatus.CANCELLED, timezone.now()
            job.cancel_requested = True
            job.log += _line("已取消（還在排隊）")
            job.save(update_fields=["status", "finished_at", "cancel_requested", "log"])
        elif job.status == JobStatus.RUNNING and not job.cancel_requested:
            job.cancel_requested = True
            job.log += _line("收到取消要求，下一個步驟停止")
            job.save(update_fields=["cancel_requested", "log"])
    return job


def reap_stale(stale_seconds: int | None = None) -> int:
    """Running jobs whose worker died (no heartbeat): back to the queue, or failed after max attempts."""
    stale_seconds = stale_seconds or settings.COLLECT_STALE_SECONDS
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)
    reaped = 0
    with transaction.atomic():
        for job in Job.objects.select_for_update(skip_locked=True).filter(
            status=JobStatus.RUNNING, heartbeat_at__lt=cutoff
        ):
            reason = f"worker 中斷（超過 {stale_seconds} 秒沒有心跳）"
            if job.attempts < job.max_attempts:
                append_log(job.pk, f"{reason}，重新排隊", status=JobStatus.PENDING, error=reason)
                enqueue(job)
            else:
                _finish(job, JobStatus.FAILED, f"{reason}；已執行 {job.attempts} 次，不再重試", error=reason)
            reaped += 1
    return reaped


def schedule_due() -> int:
    started = 0
    now = timezone.now()
    for source in CollectSource.objects.filter(enabled=True, interval_minutes__gt=0):
        last = source.jobs.order_by("-created_at").values_list("created_at", flat=True).first()
        if last is None or last <= now - timedelta(minutes=source.interval_minutes):
            _, created = start_job(source, trigger=JobTrigger.SCHEDULE)
            started += int(created)
    return started
