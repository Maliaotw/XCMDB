import math
from datetime import UTC, datetime, timedelta

from django.db import transaction
from django.db.models import Avg
from django.db.models.functions import Extract, Floor
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.inventory.models import Resource
from apps.rbac import services as rbac
from apps.rbac.drf import ScopedViewSetMixin

from . import services, signing
from .auth import AgentSignatureAuthentication, IsAgent, refused
from .filters import AgentFilter
from .models import HOST_KINDS, Agent, LoadSample
from .serializers import (
    AgentCreatedSerializer,
    AgentDetailSerializer,
    AgentSerializer,
    LoadSeriesSerializer,
    ReportAcceptedSerializer,
    ReportSerializer,
)


class AgentRateThrottle(SimpleRateThrottle):
    """Per agent key, not per IP: 40 simulated agents share one address."""

    scope = "agent"

    def get_cache_key(self, request, view):
        agent = request.auth
        return self.cache_format % {"scope": self.scope, "ident": agent.key_id} if isinstance(agent, Agent) else None


class AgentReportView(APIView):
    """Agent 回報（HMAC 簽章，不用登入）. 同一個 nonce 只收一次；時間戳差超過 5 分鐘就拒收。"""

    authentication_classes = [AgentSignatureAuthentication]
    permission_classes = [IsAgent]
    throttle_classes = [AgentRateThrottle]

    @extend_schema(
        operation_id="agent_report",
        summary="Agent 回報負載、進程與監聽埠",
        request=ReportSerializer,
        responses=ReportAcceptedSerializer,
    )
    def post(self, request):
        agent: Agent = request.auth
        serializer = ReportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            services.record_report(agent, serializer.validated_data)
        except services.AgentGone:
            raise refused("這把金鑰已經撤銷或換過了") from None
        agent.refresh_from_db()
        return Response({"state": services.state_of(agent), "interval": agent.interval})


class AgentViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Agent：每台主機一把金鑰. 建立時回傳 secret 一次；DELETE 是撤銷（保留歷史）。"""

    scope_field = "resource__node"
    view_permission = "agent.view"
    change_permission = "agent.manage"
    queryset = Agent.objects.select_related("resource", "created_by")
    filterset_class = AgentFilter
    search_fields = ["resource__name", "hostname", "key_id"]
    ordering_fields = ["resource__name", "last_seen_at", "created_at"]
    ordering = ["resource__name", "id"]
    audit_target_type = "agent"

    def get_serializer_class(self):
        if self.action == "create":
            return AgentCreatedSerializer
        if self.action == "retrieve":
            return AgentDetailSerializer
        return AgentSerializer

    def get_queryset(self):
        # agent.view shows a host's name, IP and line, so it never reaches further than resource.view.
        return rbac.scoped(super().get_queryset(), self.request.user, "resource.view", "resource__node")

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        field = getattr(serializer, "fields", {}).get("resource")
        if field is not None and getattr(field, "queryset", None) is not None:
            # Hosts you can't see get the same 400 as hosts that don't exist.
            field.queryset = rbac.scoped(
                Resource.objects.filter(kind__in=HOST_KINDS), self.request.user, "resource.view", "node"
            )
        return serializer

    @extend_schema(summary="註冊 Agent（或為撤銷過的主機換新金鑰）；secret 只回傳這一次")
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resource = serializer.validated_data["resource"]
        if not rbac.has_on_node(request.user, "agent.manage", resource.node):
            raise exceptions.PermissionDenied("你不能為這台主機註冊 agent")
        key_id, salt = signing.new_key()
        with transaction.atomic():
            agent = Agent.objects.select_for_update().filter(resource=resource).first()
            if agent is not None and agent.revoked_at is None:
                raise exceptions.ValidationError({"resource": "這台主機已經有 agent；要換金鑰請先撤銷"})
            if agent is None:
                agent = Agent(resource=resource)
            agent.key_id, agent.salt, agent.revoked_at, agent.last_seen_at = key_id, salt, None, None
            agent.created_by = request.user
            agent.snapshot, agent.hostname, agent.agent_version, agent.hardware_at = {}, "", "", None
            agent.save()
        audit.record(
            request,
            audit.AuditAction.AGENT_REGISTER,
            target_type="agent",
            target_id=agent.pk,
            target_name=str(agent),
            node=resource.node,
        )
        agent.secret = signing.derive_secret(agent.key_id, agent.salt)
        out = AgentCreatedSerializer(agent, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    @extend_schema(summary="撤銷 Agent（主機變回未納管，負載歷史保留到過期）", responses={204: None})
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        if instance.revoked_at is not None:
            raise exceptions.ValidationError("這個 agent 已經撤銷了")
        services.revoke(instance)
        audit.record(
            self.request,
            audit.AuditAction.AGENT_REVOKE,
            target_type="agent",
            target_id=instance.pk,
            target_name=str(instance),
            node=instance.resource.node,
        )

    @extend_schema(
        operation_id="agents_samples",
        summary="負載曲線（最多 7 天；自動依時間分桶取平均）",
        parameters=[OpenApiParameter("hours", int, description="幾小時內（1–168），預設 24")],
        responses=LoadSeriesSerializer,
    )
    @action(detail=True, methods=["get"])
    def samples(self, request, pk=None):
        agent = self.get_object()
        try:
            hours = min(max(int(request.query_params.get("hours", 24)), 1), 168)
        except ValueError:
            raise exceptions.ValidationError({"hours": "要是 1 到 168 的整數"}) from None
        bucket = max(60, math.ceil(hours * 3600 / 360))  # at most ~360 points per curve
        since = timezone.now() - timedelta(hours=hours)
        rows = (
            LoadSample.objects.filter(agent=agent, at__gte=since)
            .annotate(
                bucket=Floor(Extract("at", "epoch", tzinfo=UTC) / bucket)
            )  # epoch of the instant, not of Taipei wall time
            .values("bucket")
            .annotate(
                cpu_percent=Avg("cpu_percent"),
                load1=Avg("load1"),
                mem_percent=Avg("mem_percent"),
                disk_percent=Avg("disk_percent"),
                net_rx_bps=Avg("net_rx_bps"),
                net_tx_bps=Avg("net_tx_bps"),
            )
            .order_by("bucket")
        )
        tz = timezone.get_current_timezone()
        points = [
            {
                **{k: v for k, v in r.items() if k != "bucket"},
                "at": datetime.fromtimestamp(int(r["bucket"]) * bucket, tz=tz),
            }
            for r in rows
        ]
        return Response(LoadSeriesSerializer({"hours": hours, "bucket_seconds": bucket, "points": points}).data)
