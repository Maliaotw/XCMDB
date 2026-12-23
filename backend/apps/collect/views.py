from django.db.models import Count, Prefetch
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.rbac.drf import ScopedViewSetMixin
from apps.rbac.services import has_on_node

from . import runner
from .filters import ChangeFilter, JobFilter
from .models import AttributionRule, ChangeRecord, CollectSource, Job
from .serializers import (
    AttributionRuleSerializer,
    ChangeRecordSerializer,
    CollectSourceSerializer,
    JobDetailSerializer,
    JobSerializer,
)


class CollectSourceViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """採集來源. 留空業務線＝平台級：只有綁在公司節點的人看得到、跑得動。"""

    queryset = CollectSource.objects.annotate(resource_count=Count("resources")).prefetch_related(
        Prefetch("jobs", queryset=Job.objects.order_by("-created_at")[:1], to_attr="recent_jobs")
    )
    serializer_class = CollectSourceSerializer
    view_permission = "job.view"
    change_permission = "collect.change"
    action_permissions = {"run": "job.run"}
    filterset_fields = ["kind", "enabled"]
    search_fields = ["name", "endpoint"]
    ordering = ["name"]

    @extend_schema(
        request=None,
        responses={
            202: OpenApiResponse(JobSerializer, description="已建立任務，排隊中"),
            409: OpenApiResponse(JobSerializer, description="已經有任務在排隊或執行，回傳那一筆"),
        },
    )
    @action(detail=True, methods=["post"])
    def run(self, request, pk=None):
        """立即採集."""
        source = self.get_object()
        if not source.enabled:
            return Response({"detail": "這個來源停用中"}, status=status.HTTP_409_CONFLICT)
        job, created = runner.start_job(source, request.user)
        if created:
            from apps.audit import services as audit

            audit.record(
                request,
                audit.AuditAction.RUN,
                target_type="collectsource",
                target_id=source.pk,
                target_name=source.name,
                node=source.node,
            )
        return Response(
            JobSerializer(job).data, status=status.HTTP_202_ACCEPTED if created else status.HTTP_409_CONFLICT
        )


class JobViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """採集任務. 日誌只寫筆數和錯誤，不寫資源名稱；資源層級的細節在 /changes（照資源的業務線過濾）。"""

    queryset = Job.objects.select_related("source", "requested_by")
    scope_field = "source__node"
    view_permission = "job.view"
    change_permission = "job.run"
    action_permissions = {"cancel": "job.run"}
    filterset_class = JobFilter
    ordering = ["-created_at", "-id"]

    def get_serializer_class(self):
        return JobDetailSerializer if self.action == "retrieve" else JobSerializer

    @extend_schema(request=None, responses={200: JobSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        job = runner.request_cancel(self.get_object())
        from apps.audit import services as audit

        audit.record(
            request,
            audit.AuditAction.CANCEL,
            target_type="job",
            target_id=job.pk,
            target_name=str(job),
            node=job.source.node,
        )
        return Response(JobSerializer(job).data)


class ChangeRecordViewSet(ScopedViewSetMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """變更紀錄時間軸. 每筆照資源「現在」的業務線過濾：看不到的資源，它的變更也看不到。"""

    queryset = ChangeRecord.objects.select_related("source")
    serializer_class = ChangeRecordSerializer
    scope_field = "resource__node"
    view_permission = "resource.view"
    filterset_class = ChangeFilter
    ordering = ["-created_at", "-id"]


class AttributionRuleViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """自動歸屬規則. 在內建標籤慣例（business/service/env）之前比對；只列出歸到你範圍內節點的規則，修改要平台管理員。"""

    # Rules apply to every source, so writing one is a platform decision (collect.change on the
    # 公司 node). Reading follows the target node: you only see rules that point into your lines.

    queryset = AttributionRule.objects.select_related("node")
    serializer_class = AttributionRuleSerializer
    scope_field = "node"
    view_permission = "job.view"
    change_permission = "collect.change"
    ordering = ["priority", "id"]

    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method not in ("GET", "HEAD", "OPTIONS") and not has_on_node(request.user, "collect.change", None):
            raise PermissionDenied("歸屬規則會套用到所有來源，只有平台管理員（綁在公司節點）能改")
