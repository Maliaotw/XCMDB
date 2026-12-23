"""VM 申請的每個按鈕. Every state move is a conditional UPDATE from the state the button expects."""

from __future__ import annotations

from django.db import transaction
from django.db.models import F, Value
from django.db.models.functions import Concat
from django.utils import timezone
from rest_framework import exceptions

from apps.approvals import services as approvals
from apps.approvals.models import ApprovalKind
from apps.audit import services as audit
from apps.rbac import services as rbac
from core.exceptions import Conflict

from .models import TRANSITIONS, RequestStatus, VMRequest

S = RequestStatus


def line(message: str) -> str:
    return f"{timezone.localtime():%H:%M:%S} {message}\n"


def move(req: VMRequest, to: str, *, frm: tuple[str, ...] | None = None, message: str = "", **fields) -> bool:
    """Move `req` to `to` only if it is still in one of `frm` (default: every state allowed to go there)."""
    allowed = frm or tuple(s for s, targets in TRANSITIONS.items() if to in targets)
    assert all(to in TRANSITIONS[s] for s in allowed), f"{allowed} → {to} is not in TRANSITIONS"
    updates = dict(status=to, **fields)
    if message:
        updates["log"] = Concat(F("log"), Value(line(message)))
    moved = VMRequest.objects.filter(pk=req.pk, status__in=allowed).update(**updates)
    if moved:
        req.refresh_from_db()
    return bool(moved)


def _own(req: VMRequest, user) -> None:
    if req.requester_id != user.pk:
        raise exceptions.PermissionDenied("只有申請人能這樣做")
    if not rbac.has_on_node(user, "vm.request", req.node):
        raise exceptions.PermissionDenied("你已經沒有這個業務線的 VM 申請權限")


def submit(req: VMRequest, user, request=None) -> VMRequest:
    _own(req, user)
    with transaction.atomic():
        req = VMRequest.objects.select_for_update().get(pk=req.pk)
        if req.status != S.DRAFT:
            raise Conflict(f"這張申請是「{req.get_status_display()}」，不能再送出")
        approval = approvals.open_request(
            kind=ApprovalKind.VM_PROVISION,
            title=f"VM 申請：{req.name}（{req.cpu} vCPU / {req.memory_gb} GB / {req.disk_gb} GB）",
            node=req.node,
            requester=user,
        )
        move(
            req, S.PENDING, frm=(S.DRAFT,), message="送出申請，等待核准", approval=approval, submitted_at=timezone.now()
        )
        audit.record(
            request,
            audit.AuditAction.SUBMIT,
            target_type="vmrequest",
            target_id=req.pk,
            target_name=str(req),
            node=req.node,
        )
    return req


def withdraw(req: VMRequest, user, request=None) -> VMRequest:
    _own(req, user)
    with transaction.atomic():
        if not move(req, S.WITHDRAWN, message="申請人撤回"):
            raise Conflict("只有草稿或待核准的申請能撤回")
        if req.approval_id:
            approvals.withdraw(req.approval)
        audit.record(
            request,
            audit.AuditAction.WITHDRAW,
            target_type="vmrequest",
            target_id=req.pk,
            target_name=str(req),
            node=req.node,
        )
    return req


def on_approval_decided(approval, approved: bool, request) -> None:
    """Called by approvals.decide inside its transaction."""
    req = VMRequest.objects.get(approval=approval)
    who = approval.decided_by.display_name or approval.decided_by.username
    if approved:
        if not move(req, S.PROVISIONING, frm=(S.PENDING,), message=f"{who} 核准，開始佈建"):
            raise Conflict("這張申請不是待核准")
        from .runner import enqueue

        enqueue(req)
    elif not move(req, S.REJECTED, frm=(S.PENDING,), message=f"{who} 駁回：{approval.comment or '（沒有說明）'}"):
        raise Conflict("這張申請不是待核准")


def retry(req: VMRequest, user, request=None) -> VMRequest:
    if not rbac.has_on_node(user, "approval.decide", req.node):
        raise exceptions.PermissionDenied("重試佈建要有這個業務線的審批權限")
    with transaction.atomic():
        who = user.display_name or user.username
        # `attempts` only ever grows: it fences stale workers, so a retry adds budget instead of resetting it.
        if not move(
            req,
            S.PROVISIONING,
            frm=(S.FAILED,),
            message=f"{who} 要求重試",
            max_attempts=F("attempts") + 3,
            error="",
            finished_at=None,
        ):
            raise Conflict("只有失敗的申請能重試")
        from .runner import enqueue

        enqueue(req)
        audit.record(
            request,
            audit.AuditAction.RETRY,
            target_type="vmrequest",
            target_id=req.pk,
            target_name=str(req),
            node=req.node,
        )
    return req
