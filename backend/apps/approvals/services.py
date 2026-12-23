"""Deciding an approval: one conditional UPDATE, so a request can only ever be decided once.

Two admins pressing 核准 at the same moment both send `UPDATE … WHERE status = 'pending'`;
Postgres lets the first one through and the second one updates zero rows and gets 409.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string
from rest_framework import exceptions

from apps.audit import services as audit
from apps.rbac import services as rbac
from core.exceptions import Conflict

from .models import ApprovalRequest, ApprovalStatus

#: kind → "module.function(approval, approved: bool, request)" called inside the deciding transaction
HANDLERS = {
    "vm.provision": "apps.provision.services.on_approval_decided",
    "config.push": "apps.configmgmt.services.on_approval_decided",
}


def open_request(*, kind: str, title: str, node, requester) -> ApprovalRequest:
    return ApprovalRequest.objects.create(kind=kind, title=title[:200], node=node, requester=requester)


#: kind → the code an approver also needs on the node, so they can open what they approve
#: (a config push's hosts and diffs are behind config.view)
ALSO_REQUIRES = {"config.push": "config.view"}


def _may_decide(user, approval: ApprovalRequest) -> bool:
    extra = ALSO_REQUIRES.get(approval.kind)
    return rbac.has_on_node(user, "approval.decide", approval.node) and (
        extra is None or rbac.has_on_node(user, extra, approval.node)
    )


def can_decide(user, approval: ApprovalRequest) -> bool:
    return _may_decide(user, approval) and approval.requester_id != user.pk


def decide(approval: ApprovalRequest, user, *, approve: bool, comment: str = "", request=None) -> ApprovalRequest:
    if not _may_decide(user, approval):
        raise exceptions.PermissionDenied("你不能審批這個業務線的申請")
    if approval.requester_id == user.pk:
        raise exceptions.PermissionDenied("不能審批自己送出的申請")
    status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    with transaction.atomic():
        moved = ApprovalRequest.objects.filter(pk=approval.pk, status=ApprovalStatus.PENDING).update(
            status=status, decided_by=user, decided_at=timezone.now(), comment=comment[:2000]
        )
        if not moved:
            raise Conflict("這張申請已經處理過了")
        approval.refresh_from_db()
        handler = HANDLERS.get(approval.kind)
        if handler:
            import_string(handler)(approval, approve, request)
        audit.record(
            request,
            audit.AuditAction.APPROVE if approve else audit.AuditAction.REJECT,
            actor=user,
            target_type="approval",
            target_id=approval.pk,
            target_name=approval.title,
            node=approval.node,
            changes=[{"field": "comment", "label": "審批意見", "old": None, "new": comment}] if comment else [],
        )
    return approval


def withdraw(approval: ApprovalRequest) -> bool:
    """Requester pulled it back; True if it was still pending."""
    return bool(
        ApprovalRequest.objects.filter(pk=approval.pk, status=ApprovalStatus.PENDING).update(
            status=ApprovalStatus.WITHDRAWN
        )
    )
