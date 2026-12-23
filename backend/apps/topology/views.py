from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, permissions, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.models import ManagedState
from apps.org.models import BusinessNode
from apps.rbac import services as rbac

from .graph import VIEWS, Builder, NodeType


class TopologyNodeSerializer(serializers.Serializer):
    id = serializers.CharField()
    type = serializers.ChoiceField(choices=NodeType.choices)
    label = serializers.CharField()
    sublabel = serializers.CharField(allow_blank=True)
    resource_id = serializers.IntegerField(allow_null=True, help_text="點了可以打開的資源；範圍外或平台物件是 null")
    kind = serializers.CharField(allow_null=True, help_text="資源類型（server、vm…）或業務線節點類型")
    managed_state = serializers.ChoiceField(choices=ManagedState.choices, allow_null=True)


class TopologyEdgeSerializer(serializers.Serializer):
    id = serializers.CharField()
    source = serializers.CharField()
    target = serializers.CharField()
    label = serializers.CharField(allow_blank=True)


class ManagedCountsSerializer(serializers.Serializer):
    managed = serializers.IntegerField()
    lost = serializers.IntegerField()
    unmanaged = serializers.IntegerField()


class TopologySerializer(serializers.Serializer):
    view = serializers.ChoiceField(choices=list(VIEWS))
    nodes = TopologyNodeSerializer(many=True)
    edges = TopologyEdgeSerializer(many=True)
    truncated = serializers.BooleanField(help_text="節點超過上限被截斷了；請用業務線或機房篩選")
    managed_counts = ManagedCountsSerializer()


class CanViewResources(permissions.BasePermission):
    message = "沒有檢視資源的權限"

    def has_permission(self, request, view):
        return rbac.has_any(request.user, "resource.view")


class TopologyView(APIView):
    """拓樸圖（網路、虛擬化、業務線、雲端）. 依你的範圍過濾；範圍外的鄰居只顯示「範圍外的設備」。"""

    permission_classes = [permissions.IsAuthenticated, CanViewResources]

    @extend_schema(
        operation_id="topology_retrieve",
        summary="拓樸圖",
        parameters=[
            OpenApiParameter("view", str, OpenApiParameter.PATH, enum=list(VIEWS)),
            OpenApiParameter("node", int, description="只看這個業務線節點底下"),
            OpenApiParameter("idc", int, description="只看這間機房（網路、業務線視圖）"),
        ],
        responses=TopologySerializer,
    )
    def get(self, request, view: str):
        if view not in VIEWS:
            raise exceptions.NotFound("沒有這種拓樸視圖")
        node = None
        if request.query_params.get("node"):
            visible = BusinessNode.objects.filter(rbac.scope_for(request.user, "business.view").q(""))
            node = get_object_or_404(visible, pk=_int(request.query_params["node"], "node"))
        idc = _int(request.query_params["idc"], "idc") if request.query_params.get("idc") else None
        graph = VIEWS[view](Builder(request.user, node=node, idc_id=idc))
        return Response(TopologySerializer(graph.as_dict()).data)


def _int(value: str, name: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise exceptions.ValidationError({name: "要是整數"}) from None
