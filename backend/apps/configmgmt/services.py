"""下發任務的每個按鈕：建立（dry-run 或正式）、核准後排隊、重跑失敗的、用舊版重跑、取消."""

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

from .inventory import host_context, hosts_under, needs_approval, variables_for
from .models import (
    HOST_FAILED,
    TRANSITIONS,
    ConfigRun,
    ConfigRunHost,
    ConfigTemplate,
    RunMode,
    RunStatus,
    TemplateVersion,
)
from .rendering import dest_allowed

R = RunStatus
MAX_HOSTS = 200


def line(message: str) -> str:
    return f"{timezone.localtime():%H:%M:%S} {message}\n"


def move(run: ConfigRun, to: str, *, frm: tuple[str, ...] | None = None, message: str = "", **fields) -> bool:
    allowed = frm or tuple(s for s, targets in TRANSITIONS.items() if to in targets)
    assert all(to in TRANSITIONS[s] for s in allowed), f"{allowed} → {to} is not in TRANSITIONS"
    updates = dict(status=to, **fields)
    if message:
        updates["log"] = Concat(F("log"), Value(line(message)))
    moved = ConfigRun.objects.filter(pk=run.pk, status__in=allowed).update(**updates)
    if moved:
        run.refresh_from_db()
    return bool(moved)


def template_visible(user, template: ConfigTemplate) -> bool:
    if template.node_id is None:
        return rbac.has_any(user, "config.view")
    return rbac.has_on_node(user, "config.view", template.node)


def check_target(version: TemplateVersion, node, user) -> None:
    """Who may push this version where: `config.push` on the node, a visible template, a line
    template only inside its own line, a file only into an allowed directory."""
    if not rbac.has_on_node(user, "config.push", node):
        raise exceptions.PermissionDenied("你不能對這個業務線下發配置")
    template = version.template
    if not template_visible(user, template):
        raise exceptions.ValidationError({"version": ["找不到這個模板版本"]})
    if template.node_id is not None and not node.path.startswith(template.node.path):
        raise exceptions.ValidationError({"node": [f"這個模板屬於「{template.node.full_name()}」，只能下發到它底下"]})
    if template.kind == "file" and not dest_allowed(version.dest):
        raise exceptions.ValidationError({"version": [f"目的路徑 {version.dest} 不在允許下發的目錄裡"]})


def _who(user) -> str:
    return user.display_name or user.username


def create_run(
    *,
    version: TemplateVersion,
    node,
    mode: str,
    user,
    request=None,
    resource_ids=None,
    tags: dict | None = None,
    parent: ConfigRun | None = None,
) -> ConfigRun:
    check_target(version, node, user)
    hosts = hosts_under(node, resource_ids=resource_ids, tags=tags)
    if not hosts:
        raise exceptions.ValidationError({"node": ["這個範圍沒有可下發的主機（要先登記 SSH 連線方式）"]})
    if len(hosts) > MAX_HOSTS:
        raise exceptions.ValidationError({"node": [f"一次最多下發 {MAX_HOSTS} 台，這個範圍有 {len(hosts)} 台"]})

    rows, prod = [], False
    for access in hosts:
        ctx, nodes = host_context(access)
        prod = prod or needs_approval(nodes)
        rows.append(
            ConfigRunHost(
                resource=access.resource,
                name=ctx.name,
                address=f"{access.user}@{ctx.address}:{access.port}",
                variables=variables_for(version, access, nodes),
            )
        )
    wait = mode == RunMode.APPLY and prod
    label = RunMode(mode).label
    with transaction.atomic():
        run = ConfigRun.objects.create(
            version=version,
            node=node,
            mode=mode,
            requested_by=user,
            parent=parent,
            needs_approval=False,
            status=R.QUEUED,
            log=line(f"{_who(user)} 建立「{label}」：{version}，{len(rows)} 台主機"),
        )
        for r in rows:
            r.run = run
        ConfigRunHost.objects.bulk_create(rows)
        if wait:
            approval = approvals.open_request(
                kind=ApprovalKind.CONFIG_PUSH,
                title=f"配置下發：{version} → {node.full_name()}（{len(rows)} 台）",
                node=node,
                requester=user,
            )
            ConfigRun.objects.filter(pk=run.pk).update(
                needs_approval=True,
                approval=approval,
                status=R.AWAITING_APPROVAL,
                log=Concat(F("log"), Value(line("目標含正式環境（prod），等待審批"))),
            )
            run.refresh_from_db()
        else:
            from .runner import enqueue

            enqueue(run)
        audit.record(
            request,
            audit.AuditAction.CONFIG_RUN,
            actor=user,
            target_type="configrun",
            target_id=run.pk,
            target_name=str(run),
            node=node,
            changes=[
                {"field": "mode", "label": "方式", "old": None, "new": label},
                {"field": "hosts", "label": "主機", "old": None, "new": "、".join(r.name for r in rows)[:500]},
            ],
        )
    return run


def on_approval_decided(approval, approved: bool, request) -> None:
    """Called by approvals.decide inside its transaction."""
    run = ConfigRun.objects.get(approval=approval)
    who = _who(approval.decided_by)
    if approved:
        if not move(run, R.QUEUED, frm=(R.AWAITING_APPROVAL,), message=f"{who} 核准，排隊執行"):
            raise Conflict("這個下發任務不是待核准")
        from .runner import enqueue

        enqueue(run)
    elif not move(
        run, R.REJECTED, frm=(R.AWAITING_APPROVAL,), message=f"{who} 駁回：{approval.comment or '（沒有說明）'}"
    ):
        raise Conflict("這個下發任務不是待核准")
    else:
        _skip_hosts(run, "審批被駁回，沒有執行")


def _skip_hosts(run: ConfigRun, message: str) -> None:
    """A run that will never execute: its hosts say so instead of 等待中 forever."""
    from .models import HostStatus

    run.hosts.filter(status=HostStatus.PENDING).update(status=HostStatus.SKIPPED, message=message)
    stats = {s.value: 0 for s in HostStatus}
    for status in run.hosts.values_list("status", flat=True):
        stats[status] += 1
    ConfigRun.objects.filter(pk=run.pk).update(stats=stats)


def rerun(
    run: ConfigRun,
    user,
    *,
    only_failed: bool,
    version: TemplateVersion | None = None,
    mode: str | None = None,
    request=None,
) -> ConfigRun:
    """重跑：只跑失敗的那幾台、換成正式下發，或用同模板的另一個版本（舊版＝回滾）."""
    if run.status not in (R.SUCCEEDED, R.PARTIAL, R.FAILED):
        raise Conflict("任務還沒結束，不能重跑")
    version = version or run.version
    if version.template_id != run.version.template_id:
        raise exceptions.ValidationError({"version": ["只能換成同一個模板的版本"]})
    hosts = run.hosts.exclude(resource=None)
    if only_failed:
        hosts = hosts.filter(status__in=HOST_FAILED)
    ids = list(hosts.values_list("resource_id", flat=True))
    if not ids:
        raise exceptions.ValidationError({"only_failed": ["沒有失敗的主機可以重跑"]})
    return create_run(
        version=version, node=run.node, mode=mode or run.mode, user=user, request=request, resource_ids=ids, parent=run
    )


def cancel(run: ConfigRun, user, request=None) -> ConfigRun:
    if run.requested_by_id != user.pk and not rbac.has_on_node(user, "config.push", run.node):
        raise exceptions.PermissionDenied("你不能取消這個下發任務")
    with transaction.atomic():
        if run.approval_id:
            # Same lock order as approvals.decide (approval row, then the run): a cancel racing an
            # approve waits instead of deadlocking.
            type(run.approval).objects.select_for_update().filter(pk=run.approval_id).first()
        if not move(run, R.CANCELLED, frm=(R.AWAITING_APPROVAL, R.QUEUED), message=f"{_who(user)} 取消"):
            raise Conflict("只有待核准或排隊中的任務能取消")
        if run.approval_id:
            approvals.withdraw(run.approval)
        _skip_hosts(run, "任務已取消，沒有執行")
        audit.record(
            request,
            audit.AuditAction.CANCEL,
            actor=user,
            target_type="configrun",
            target_id=run.pk,
            target_name=str(run),
            node=run.node,
        )
    return run


def new_version(template: ConfigTemplate, user, request=None, **fields) -> TemplateVersion:
    with transaction.atomic():
        ConfigTemplate.objects.select_for_update().filter(pk=template.pk).get()
        last = template.versions.order_by("-number").values_list("number", flat=True).first() or 0
        version = TemplateVersion.objects.create(template=template, number=last + 1, created_by=user, **fields)
        ConfigTemplate.objects.filter(pk=template.pk).update(updated_at=timezone.now())
        audit.record(
            request,
            audit.AuditAction.CREATE,
            actor=user,
            target_type="templateversion",
            target_id=version.pk,
            target_name=str(version),
            node=template.node,
            changes=[{"field": "note", "label": "這版改了什麼", "old": None, "new": version.note or None}],
        )
    return version
