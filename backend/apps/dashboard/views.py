from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents.models import HOST_KINDS
from apps.assets.models import Device
from apps.inventory.models import ManagedState, Resource, ResourceKind, Source
from apps.org.models import BusinessNode, NodeKind
from apps.rbac import services


class CountItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class LineCountSerializer(serializers.Serializer):
    node = serializers.IntegerField()
    name = serializers.CharField()
    count = serializers.IntegerField()


class DashboardSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    unassigned = serializers.IntegerField(allow_null=True, help_text="只有公司層級範圍才算得出來")
    by_line = LineCountSerializer(many=True)
    by_source = CountItemSerializer(many=True)
    by_kind = CountItemSerializer(many=True)
    warranty_expiring = serializers.IntegerField(help_text="90 天內過保的實體設備")
    by_managed = CountItemSerializer(
        many=True, help_text="主機（實體伺服器、VM、雲主機）的納管狀態：已納管、失聯、未納管"
    )


class DashboardSummaryView(APIView):
    @extend_schema(
        operation_id="dashboard_summary", responses=DashboardSummarySerializer, summary="儀表板（依你的範圍）"
    )
    def get(self, request):
        scope = services.scope_for(request.user, "resource.view")
        visible = Resource.objects.filter(scope.q("node"))

        lines = BusinessNode.objects.filter(kind=NodeKind.LINE).order_by("sort", "name")
        by_line = []
        for line in lines:
            if not (scope.everything or any(p.startswith(line.path) or line.path.startswith(p) for p in scope.paths)):
                continue
            n = visible.filter(node__path__startswith=line.path).count()
            by_line.append({"node": line.pk, "name": line.name, "count": n})

        def grouped(field, choices):
            counts = dict(visible.values_list(field).annotate(n=Count("id")).values_list(field, "n"))
            return [{"key": k, "label": label, "count": counts.get(k, 0)} for k, label in choices]

        hosts = visible.filter(kind__in=HOST_KINDS)  # 納管 only means something for hosts that can run an agent
        soon = timezone.localdate() + timedelta(days=90)
        warranty = Device.objects.filter(scope.q("node")).filter(
            Q(warranty_until__isnull=False, warranty_until__lte=soon)
        )
        return Response(
            {
                "total": visible.count(),
                "unassigned": Resource.objects.filter(node=None).count() if scope.everything else None,
                "by_line": by_line,
                "by_source": grouped("source", Source.choices),
                "by_kind": grouped("kind", ResourceKind.choices),
                "warranty_expiring": warranty.count(),
                "by_managed": [
                    {"key": k, "label": label, "count": hosts.filter(managed_state=k).count()}
                    for k, label in ManagedState.choices
                ],
            }
        )
