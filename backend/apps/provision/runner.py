"""Provisioning worker side: claim → build → write the VM into the CMDB → done/failed.

Same shape as the collect runner: the row is the state, the Celery message only names it.
`running` + `attempts` fence a stale worker: a finish only lands if this attempt still owns the row.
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

from .models import RequestStatus, VMRequest
from .provisioners import ProvisionError, provisioner_for
from .services import line

log = logging.getLogger(__name__)
S = RequestStatus


def enqueue(req: VMRequest, countdown: int = 0) -> None:
    def send():
        from .tasks import provision_vm_task

        provision_vm_task.apply_async((req.pk,), countdown=countdown)

    transaction.on_commit(send)


def _append(pk: int, message: str, **fields) -> int:
    return VMRequest.objects.filter(pk=pk).update(log=Concat(F("log"), Value(line(message))), **fields)


def _claim(pk: int) -> VMRequest | None:
    with transaction.atomic():
        req = (
            VMRequest.objects.select_for_update(of=("self",))
            .select_related("cluster__vcenter", "node", "requester")
            .filter(pk=pk)
            .first()
        )
        if req is None or req.status != S.PROVISIONING or req.running:
            return None  # already done, failed, or another worker has it
        if req.attempts >= req.max_attempts:
            reason = f"已佈建 {req.attempts} 次都沒有完成（worker 中斷或逾時），不再重試"
            req.status, req.finished_at, req.error = S.FAILED, timezone.now(), reason
            req.log += line(reason)
            req.save(update_fields=["status", "finished_at", "error", "log"])
            audit.record(
                None,
                audit.AuditAction.PROVISION_FAILED,
                system=True,
                target_type="vmrequest",
                target_id=req.pk,
                target_name=str(req),
                node=req.node,
                changes=[{"field": "error", "label": "失敗原因", "old": None, "new": reason}],
            )
            return None
        req.running = True
        req.attempts += 1
        req.heartbeat_at = timezone.now()
        req.error = ""
        req.log += line(f"第 {req.attempts} 次佈建開始")
        req.save(update_fields=["running", "attempts", "heartbeat_at", "error", "log"])
        return req


def _mine(req: VMRequest):
    return VMRequest.objects.filter(pk=req.pk, status=S.PROVISIONING, running=True, attempts=req.attempts)


class _Heartbeat(threading.Thread):
    """Beats from its own thread and DB connection while `build()` blocks (a slow CreateVM must not
    look like a dead worker to the reaper)."""

    def __init__(self, req: VMRequest):
        super().__init__(daemon=True, name=f"heartbeat-vmrequest-{req.pk}")
        self.req = req
        self.interval = max(1.0, settings.COLLECT_STALE_SECONDS / 4)
        self.stopped = threading.Event()

    def run(self):
        try:
            while not self.stopped.wait(self.interval):
                try:
                    _mine(self.req).update(heartbeat_at=timezone.now())
                except Exception:  # one DB hiccup must not end the heartbeat (the reaper would re-queue a live build)
                    log.warning("heartbeat for VM request %s failed once; retrying", self.req.pk, exc_info=True)
                    connection.close()
        finally:
            connection.close()

    def stop(self):
        self.stopped.set()
        self.join(timeout=5)


def run(pk: int) -> None:
    req = _claim(pk)
    if req is None:
        return
    heartbeat = _Heartbeat(req)
    heartbeat.start()
    try:
        _run(req)
    finally:
        heartbeat.stop()


def _run(req: VMRequest) -> None:
    def progress(message: str) -> None:
        _mine(req).update(log=Concat(F("log"), Value(line(message))), heartbeat_at=timezone.now())

    try:
        kind, provisioner, source = provisioner_for(req, progress)
        _mine(req).update(provisioner=kind)
        built = provisioner.build()
        _register(req, built, source)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ProvisionError) else f"{exc.__class__.__name__}: {exc}"
        if not isinstance(exc, ProvisionError):
            log.exception("provisioning request %s crashed", req.pk)
        _retry_or_fail(req, reason, retryable=getattr(exc, "retryable", True))


def _register(req: VMRequest, built, source) -> None:
    """Put the VM in the CMDB under the requested 業務線, in the same transaction as 完成."""
    from apps.collect.models import ChangeAction, ChangeRecord
    from apps.virtualization.models import Hypervisor, PowerState, VirtualMachine

    from .models import GuestOS

    with transaction.atomic():
        if not _mine(req).select_for_update().exists():
            log.warning("provisioning request %s attempt %s was superseded", req.pk, req.attempts)
            return
        hypervisor = None
        if built.host_key:
            hypervisor = Hypervisor.objects.filter(cluster=req.cluster, external_id=built.host_key).first()
        if hypervisor is None:
            hypervisor = req.cluster.hypervisors.order_by("name").first()
        vm = VirtualMachine.objects.filter(uuid=built.uuid).first()
        changes = []
        if vm is None:
            vm = VirtualMachine(uuid=built.uuid)
            action = ChangeAction.CREATED
        else:
            action = ChangeAction.UPDATED  # a collect run saw it first: keep its row, set what we know
        vm.name = req.name
        vm.cpu, vm.memory_gb, vm.disk_gb = req.cpu, req.memory_gb, req.disk_gb
        vm.os = GuestOS(req.os).label
        vm.power_state = PowerState.ON
        vm.ip = built.ip or vm.ip
        vm.hypervisor = hypervisor or vm.hypervisor
        vm.owner = vm.owner or req.requester
        if vm.node_id is None:
            vm.node = req.node
            changes.append(
                {
                    "field": "node",
                    "label": "業務線",
                    "node_id": req.node_id,
                    "old": None,
                    "new": req.node.full_name(),
                    "reason": f"VM 申請 #{req.pk}",
                }
            )
        vm.tags = {**(vm.tags or {}), "xcmdb_request": str(req.pk)}
        if source is not None and vm.collected_by_id in (None, source.pk):
            # The next collect of this vCenter adopts the row instead of creating a second one.
            vm.collected_by, vm.external_id, vm.last_seen_at = source, built.uuid, timezone.now()
        vm.save()
        ChangeRecord.objects.create(
            source=source,
            resource=vm,
            resource_kind=vm.kind,
            resource_name=vm.name,
            action=action,
            changes=changes,
        )
        now = timezone.now()
        _mine(req).update(
            status=S.DONE,
            running=False,
            vm=vm,
            vm_uuid=built.uuid,
            finished_at=now,
            log=Concat(F("log"), Value(line(f"完成：VM UUID {built.uuid}，掛在「{req.node.full_name()}」"))),
        )
        audit.record(
            None,
            audit.AuditAction.PROVISION,
            system=True,
            target_type="vmrequest",
            target_id=req.pk,
            target_name=str(req),
            node=req.node,
            changes=[{"field": "vm", "label": "建出的 VM", "old": None, "new": f"{vm.name}（{built.uuid}）"}],
        )


def _retry_or_fail(req: VMRequest, reason: str, retryable: bool = True) -> None:
    with transaction.atomic():
        if not retryable or req.attempts >= req.max_attempts:
            tail = "這是設定問題，重試也不會好" if not retryable else "不再重試"
            moved = _mine(req).update(
                status=S.FAILED,
                running=False,
                error=reason,
                finished_at=timezone.now(),
                log=Concat(F("log"), Value(line(f"第 {req.attempts} 次失敗：{reason}；{tail}"))),
            )
            if moved:
                audit.record(
                    None,
                    audit.AuditAction.PROVISION_FAILED,
                    system=True,
                    target_type="vmrequest",
                    target_id=req.pk,
                    target_name=str(req),
                    node=req.node,
                    changes=[{"field": "error", "label": "失敗原因", "old": None, "new": reason}],
                )
            return
        backoff = settings.COLLECT_RETRY_BACKOFF
        countdown = backoff[min(req.attempts - 1, len(backoff) - 1)] if backoff else 0
        moved = _mine(req).update(
            running=False,
            error=reason,
            log=Concat(F("log"), Value(line(f"第 {req.attempts} 次失敗：{reason}；{countdown} 秒後重試"))),
        )
        if moved:
            enqueue(req, countdown=countdown)


def reap_stale(stale_seconds: int | None = None) -> int:
    """A worker died mid-provision: give the request back to the queue (the provisioner is idempotent)."""
    stale_seconds = stale_seconds or settings.COLLECT_STALE_SECONDS
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)
    reaped = 0
    with transaction.atomic():
        for req in VMRequest.objects.select_for_update(skip_locked=True).filter(
            status=S.PROVISIONING, running=True, heartbeat_at__lt=cutoff
        ):
            _append(req.pk, f"worker 中斷（超過 {stale_seconds} 秒沒有心跳），重新排隊", running=False)
            enqueue(req)
            reaped += 1
    return reaped
