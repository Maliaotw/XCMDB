"""Worker side of a 下發任務: claim → render each host → executor → per-host results → finish.

Same shape as collect jobs and VM provisioning: the row is the state, the Celery message only
says "run config run 12". `running` + `attempts` fence a stale worker: a result only lands if
this attempt still owns the run. A worker that dies mid-push is *not* retried automatically
(half the hosts may already have the new file): the reaper fails the run, and a person re-runs
the failed hosts, which is safe because a push is idempotent.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F, Value
from django.db.models.functions import Concat
from django.utils import timezone

from apps.audit import services as audit

from .executors import ExecutorError, Hooks, HostResult, HostTarget, Plan, get_executor
from .inventory import host_context
from .models import (
    VALIDATE_COMMANDS,
    ConfigRun,
    ConfigRunHost,
    HostAccess,
    HostStatus,
    RunMode,
    RunStatus,
    TemplateKind,
)
from .rendering import RenderError, describe_users, render_file, users_spec
from .services import line

log = logging.getLogger(__name__)
R = RunStatus
H = HostStatus


def enqueue(run: ConfigRun, countdown: int = 0) -> None:
    def send():
        from .tasks import run_config_task

        run_config_task.apply_async((run.pk,), countdown=countdown)

    transaction.on_commit(send)


def _mine(run: ConfigRun):
    return ConfigRun.objects.filter(pk=run.pk, status=R.RUNNING, running=True, attempts=run.attempts)


def _log(run: ConfigRun, message: str, **fields) -> int:
    return _mine(run).update(log=Concat(F("log"), Value(line(message))), heartbeat_at=timezone.now(), **fields)


def _claim(pk: int) -> ConfigRun | None:
    with transaction.atomic():
        run = (
            ConfigRun.objects.select_for_update(of=("self",))
            .select_related("version__template", "node", "requested_by")
            .filter(pk=pk)
            .first()
        )
        if run is None or run.status != R.QUEUED or run.running:
            return None  # cancelled, waiting for 審批, finished, or another worker has it
        now = timezone.now()
        run.status, run.running, run.attempts = R.RUNNING, True, run.attempts + 1
        run.started_at = run.heartbeat_at = now
        run.log += line("開始執行")
        run.save(update_fields=["status", "running", "attempts", "started_at", "heartbeat_at", "log"])
        return run


class _Heartbeat(threading.Thread):
    def __init__(self, run: ConfigRun):
        super().__init__(daemon=True, name=f"heartbeat-configrun-{run.pk}")
        self.run_row = run
        self.interval = max(1.0, settings.COLLECT_STALE_SECONDS / 4)
        self.stopped = threading.Event()

    def run(self):
        try:
            while not self.stopped.wait(self.interval):
                _mine(self.run_row).update(heartbeat_at=timezone.now())
        finally:
            connection.close()

    def stop(self):
        self.stopped.set()
        self.join(timeout=5)


def run(pk: int) -> None:
    run_row = _claim(pk)
    if run_row is None:
        return
    heartbeat = _Heartbeat(run_row)
    heartbeat.start()
    try:
        _execute(run_row)
    except Exception as exc:  # never leave a run 執行中 because of a bug
        log.exception("config run %s crashed", pk)
        _fail_rest(run_row, f"{exc.__class__.__name__}: {exc}")
    finally:
        heartbeat.stop()
        _finish(run_row)


def _targets(run: ConfigRun) -> tuple[Plan, dict[str, ConfigRunHost]]:
    version = run.version
    kind = version.template.kind
    plan = Plan(
        kind=kind,
        check=run.mode == RunMode.CHECK,
        hosts=[],
        dest=version.dest,
        mode=version.mode,
        validate=VALIDATE_COMMANDS.get(version.validate),
    )
    by_key: dict[str, ConfigRunHost] = {}
    accesses = {
        a.resource_id: a
        for a in HostAccess.objects.select_related("resource__node").filter(
            resource_id__in=run.hosts.values_list("resource_id", flat=True)
        )
    }
    for rh in run.hosts.filter(status=H.PENDING).order_by("name", "id"):
        access = accesses.get(rh.resource_id)
        if access is None or not access.enabled or not access.target_address or access.resource.gone_at:
            _host(run, rh, HostResult("", "failed", message="這台已經不能下發（主機消失或停用了 SSH 下發）"))
            continue
        ctx, _nodes = host_context(access)
        try:
            if kind == TemplateKind.FILE:
                content = render_file(
                    version.content, rh.variables, ctx, template_name=version.template.name, version=version.number
                )
                target = HostTarget(f"h{rh.pk}", rh.name, ctx.address, access.port, access.user, content=content)
            else:
                target = HostTarget(
                    f"h{rh.pk}", rh.name, ctx.address, access.port, access.user, users=users_spec(rh.variables)
                )
        except RenderError as exc:
            _host(run, rh, HostResult("", "failed", message=str(exc)))
            continue
        plan.hosts.append(target)
        by_key[target.key] = rh
    return plan, by_key


def _host(run: ConfigRun, rh: ConfigRunHost, result: HostResult) -> None:
    status = {"ok": H.OK, "changed": H.CHANGED, "unreachable": H.UNREACHABLE}.get(result.status, H.FAILED)
    with transaction.atomic():
        if not _mine(run).select_for_update().exists():
            return  # superseded: a reaper failed this run while we were still talking to hosts
        ConfigRunHost.objects.filter(pk=rh.pk, status__in=(H.PENDING, H.RUNNING)).update(
            status=status, diff=result.diff[:200_000], message=result.message[:4000], finished_at=timezone.now()
        )
        detail = f"：{result.message[:200]}" if result.message else ""
        _log(run, f"{rh.name} {H(status).label}{detail}")


def _execute(run: ConfigRun) -> None:
    plan, by_key = _targets(run)
    if not plan.hosts:
        return
    try:
        executor = get_executor()
    except ExecutorError as exc:
        _fail_rest(run, str(exc))
        return
    _mine(run).update(executor=executor.name)

    def started(key: str) -> None:
        rh = by_key.get(key)
        if rh is not None:
            ConfigRunHost.objects.filter(pk=rh.pk, status=H.PENDING).update(status=H.RUNNING)

    def on_host(result: HostResult) -> None:
        rh = by_key.get(result.key)
        if rh is not None:
            _host(run, rh, result)

    def should_stop() -> bool:
        return not _mine(run).exists()

    hooks = Hooks(on_host=on_host, on_log=lambda m: _log(run, m), should_stop=should_stop, started=started)
    if plan.kind == TemplateKind.USERS:
        for h in plan.hosts:
            _log(run, f"{h.name} 要套用：" + describe_users(h.users or []).strip().replace("\n", "、"))
    try:
        executor.execute(plan, hooks)
    except ExecutorError as exc:
        _fail_rest(run, str(exc))


def _fail_rest(run: ConfigRun, reason: str) -> None:
    with transaction.atomic():
        if not _mine(run).select_for_update().exists():
            return
        run.hosts.filter(status__in=(H.PENDING, H.RUNNING)).update(
            status=H.FAILED, message=f"沒有執行：{reason}"[:4000], finished_at=timezone.now()
        )
        _log(run, f"錯誤：{reason}", error=reason[:4000])


def _counts(run: ConfigRun) -> dict[str, int]:
    out = {s.value: 0 for s in H}
    for status in run.hosts.values_list("status", flat=True):
        out[status] += 1
    return out


def _finish(run: ConfigRun) -> None:
    with transaction.atomic():
        if not _mine(run).select_for_update().exists():
            return
        run.hosts.filter(status__in=(H.PENDING, H.RUNNING)).update(
            status=H.FAILED, message="沒有結果", finished_at=timezone.now()
        )
        stats = _counts(run)
        bad = stats[H.FAILED] + stats[H.UNREACHABLE]
        good = stats[H.OK] + stats[H.CHANGED]
        status = R.SUCCEEDED if bad == 0 else R.FAILED if good == 0 else R.PARTIAL
        summary = f"結束：{good} 台成功（{stats[H.CHANGED]} 台有變更、{stats[H.OK]} 台沒有變更），{bad} 台失敗"
        _mine(run).update(
            status=status,
            running=False,
            stats=stats,
            finished_at=timezone.now(),
            log=Concat(F("log"), Value(line(summary))),
        )
        audit.record(
            None,
            audit.AuditAction.CONFIG_DONE,
            system=True,
            target_type="configrun",
            target_id=run.pk,
            target_name=str(run),
            node=run.node,
            changes=[{"field": "status", "label": "結果", "old": None, "new": f"{R(status).label}｜{summary}"}],
        )


def reap_stale(stale_seconds: int | None = None) -> int:
    """A worker died mid-push: fail the run (no automatic retry; re-run the failed hosts instead)."""
    stale_seconds = stale_seconds or settings.COLLECT_STALE_SECONDS
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)
    reaped = 0
    with transaction.atomic():
        for run in ConfigRun.objects.select_for_update(skip_locked=True).filter(
            status=R.RUNNING, running=True, heartbeat_at__lt=cutoff
        ):
            reason = f"worker 中斷（超過 {stale_seconds} 秒沒有心跳）"
            run.hosts.filter(status__in=(H.PENDING, H.RUNNING)).update(
                status=H.FAILED, message=f"沒有結果：{reason}，可以重跑失敗的主機", finished_at=timezone.now()
            )
            stats = _counts(run)
            good = stats[H.OK] + stats[H.CHANGED]
            ConfigRun.objects.filter(pk=run.pk).update(
                status=R.PARTIAL if good else R.FAILED,
                running=False,
                stats=stats,
                error=reason,
                finished_at=timezone.now(),
                log=Concat(F("log"), Value(line(f"{reason}，任務結束；可以重跑失敗的主機"))),
            )
            audit.record(
                None,
                audit.AuditAction.CONFIG_DONE,
                system=True,
                target_type="configrun",
                target_id=run.pk,
                target_name=str(run),
                node=run.node,
                changes=[{"field": "error", "label": "失敗原因", "old": None, "new": reason}],
            )
            reaped += 1
    return reaped
