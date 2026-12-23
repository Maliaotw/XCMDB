from __future__ import annotations

import datetime

import django_filters
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, mixins, permissions, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.collect.models import ChangeRecord
from apps.collect.serializers import ChangeRecordSerializer
from apps.rbac import services
from apps.rbac.drf import ScopedPermission, ScopedViewSetMixin

from .models import AuditAction, AuditLog
from .serializers import AuditLogSerializer, TimelineSerializer, redact_changes


class AuditFilter(django_filters.FilterSet):
    action = django_filters.MultipleChoiceFilter(choices=AuditAction.choices)
    actor = django_filters.NumberFilter()
    since = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    until = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="lt")
    q = django_filters.CharFilter(field_name="target_name", lookup_expr="icontains", label="對象名稱")

    class Meta:
        model = AuditLog
        fields = ["action", "actor", "target_type", "target_id", "since", "until", "q"]


class _PathNode:
    def __init__(self, path: str):
        self.path = path


def audit_queryset(user):
    """Rows whose 業務線 (at the time) is in the reader's audit.view scope; platform rows only from 公司."""
    scope = services.scope_for(user, "audit.view")
    return AuditLog.objects.filter(scope.q_path("node_path") | scope.q_path("prev_node_path"))


class AuditLogViewSet(ScopedViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """稽核紀錄（只能讀）. 照操作當時的業務線過濾；平台級的操作（機房、角色、登入）只有綁在公司節點的人看得到。"""

    serializer_class = AuditLogSerializer
    scope_field = "node_path"
    view_permission = "audit.view"
    filterset_class = AuditFilter
    ordering = ["-created_at", "-id"]

    def scope_node_of(self, obj):
        return _PathNode(obj.node_path) if obj.node_path else None

    def check_object_permissions(self, request, obj):
        # get_queryset already applied the scope (node_path or prev_node_path); don't re-check one path.
        for permission in self.get_permissions():
            if not isinstance(permission, ScopedPermission) and not permission.has_object_permission(
                request, self, obj
            ):
                self.permission_denied(request)

    def get_queryset(self):
        return audit_queryset(self.request.user)


# ------------------------------------------------------------------------------- 時間軸
RANK = {"change": 0, "audit": 1}  # same timestamp: audit rows sort above change rows


EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)
US = datetime.timedelta(microseconds=1)


def _encode(at, kind: str, pk: int) -> str:
    """URL-safe cursor: `<microseconds since epoch>-<type>-<id>` (no '+' or ':' to escape)."""
    return f"{(at - EPOCH) // US}-{kind}-{pk}"


def _cursor(value: str | None):
    if not value:
        return None
    try:
        micros, kind, pk = value.split("-")
        return EPOCH + int(micros) * US, RANK[kind], int(pk)
    except (ValueError, KeyError) as exc:
        raise exceptions.ValidationError({"before": "格式不對"}) from exc


def _older_than(cursor, rank: int) -> Q:
    """Rows strictly after `cursor` in (created_at, rank, id) descending order."""
    if cursor is None:
        return Q()
    at, c_rank, c_id = cursor
    q = Q(created_at__lt=at)
    if rank < c_rank:
        q |= Q(created_at=at)
    elif rank == c_rank:
        q |= Q(created_at=at, id__lt=c_id)
    return q


class CanReadTimeline(permissions.BasePermission):
    message = "沒有檢視稽核或變更紀錄的權限"

    def has_permission(self, request, view):
        return services.has_any(request.user, "audit.view") or services.has_any(request.user, "resource.view")


class TimelineView(APIView):
    """操作稽核和採集變更合在一條時間軸，新的在前.

    - 稽核紀錄要 `audit.view`（照操作當時的業務線）；變更紀錄要 `resource.view`（照資源現在的業務線）。
    - `resource=<id>`：只看一個資源（含它的 VM 申請）。
    """

    permission_classes = [permissions.IsAuthenticated, CanReadTimeline]

    @extend_schema(
        operation_id="timeline",
        summary="稽核與變更時間軸",
        parameters=[
            OpenApiParameter("before", str, description="上一頁回傳的 next"),
            OpenApiParameter("limit", int, description="筆數，預設 50，最多 100"),
            OpenApiParameter("types", str, description="audit、change，逗號分隔；預設兩種都要"),
            OpenApiParameter("resource", int, description="只看這個資源"),
            OpenApiParameter("actor", int, description="只看這個人的操作（會排除採集變更）"),
            OpenApiParameter("q", str, description="對象名稱包含"),
        ],
        responses=TimelineSerializer,
    )
    def get(self, request):
        p = request.query_params
        try:
            limit = max(1, min(int(p.get("limit", 50)), 100))
        except ValueError as exc:
            raise exceptions.ValidationError({"limit": "要是數字"}) from exc
        cursor = _cursor(p.get("before"))
        ints = {}
        for key in ("resource", "actor"):
            if p.get(key):
                try:
                    ints[key] = int(p[key])
                except ValueError as exc:
                    raise exceptions.ValidationError({key: "要是數字"}) from exc
        types = set((p.get("types") or "audit,change").split(","))
        user = request.user
        items = []

        if "audit" in types and services.has_any(user, "audit.view"):
            qs = audit_queryset(user).filter(_older_than(cursor, RANK["audit"]))
            if "resource" in ints:
                qs = qs.filter(target_id=str(ints["resource"]), target_type__in=_resource_types())
            if "actor" in ints:
                qs = qs.filter(actor_id=ints["actor"])
            if p.get("q"):
                qs = qs.filter(target_name__icontains=p["q"])
            for row in qs.order_by("-created_at", "-id")[:limit]:
                items.append(
                    {
                        "type": "audit",
                        "id": row.pk,
                        "at": row.created_at,
                        "actor_name": row.actor_name or "（匿名）",
                        "action": row.action,
                        "action_label": row.get_action_display(),
                        "target_type": row.target_type,
                        "target_id": row.target_id,
                        "target_name": row.target_name,
                        "node_name": row.node_name,
                        "changes": redact_changes(request, row.changes),
                    }
                )

        if "change" in types and "actor" not in ints and services.has_any(user, "resource.view"):
            qs = services.scoped(
                ChangeRecord.objects.select_related("source"), user, "resource.view", "resource__node"
            ).filter(_older_than(cursor, RANK["change"]))
            if "resource" in ints:
                qs = qs.filter(resource_id=ints["resource"])
            if p.get("q"):
                qs = qs.filter(resource_name__icontains=p["q"])
            rows = list(qs.order_by("-created_at", "-id")[:limit])
            data = ChangeRecordSerializer(rows, many=True, context={"request": request}).data
            for row, d in zip(rows, data, strict=True):
                items.append(
                    {
                        "type": "change",
                        "id": row.pk,
                        "at": row.created_at,
                        "actor_name": d["source_name"] or "VM 申請",
                        "action": row.action,
                        "action_label": d["action_label"],
                        "target_type": row.resource_kind,
                        "target_id": str(row.resource_id or ""),
                        "target_name": row.resource_name,
                        "node_name": "",
                        "changes": d["changes"],
                    }
                )

        items.sort(key=lambda i: (i["at"], RANK[i["type"]], i["id"]), reverse=True)
        page = items[:limit]
        nxt = None
        if len(items) > limit or (len(page) == limit and page):
            last = page[-1]
            nxt = _encode(last["at"], last["type"], last["id"])
        return Response(TimelineSerializer({"items": page, "next": nxt}).data)


def _resource_types():
    return ["resource", "device", "virtualmachine", "cloudinstance", "clouddatabase"]
