from django.db import transaction
from django.db.models import Count, Q, Sum
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.inventory.naming import node_label_map
from apps.rbac import services
from apps.rbac.drf import ScopedViewSetMixin

from .models import IDC, Device, Rack
from .serializers import DeviceSerializer, IDCSerializer, RackElevationSerializer, RackSerializer


class IDCViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """機房是平台層級：有 idc.view 就看得到，修改要在公司節點有 idc.change。"""

    queryset = IDC.objects.annotate(
        rack_count=Count("racks", distinct=True), device_count=Count("racks__devices", distinct=True)
    )
    serializer_class = IDCSerializer
    scope_field = None
    view_permission = "idc.view"
    change_permission = "idc.change"
    search_fields = ["name", "code", "address"]
    ordering_fields = ["code", "name"]
    ordering = ["code"]


class RackViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    queryset = Rack.objects.select_related("idc").annotate(
        used_u=Sum("devices__u_height", filter=Q(devices__u_start__isnull=False), default=0),
        device_count=Count("devices"),
    )
    serializer_class = RackSerializer
    scope_field = None
    view_permission = "idc.view"
    change_permission = "idc.change"
    filterset_fields = ["idc"]
    search_fields = ["name", "idc__name"]
    ordering_fields = ["name", "idc__code"]
    ordering = ["idc__code", "name"]
    action_permissions = {"elevation": "idc.view"}

    @extend_schema(operation_id="racks_elevation", responses=RackElevationSerializer, summary="機櫃 U 位圖")
    @action(detail=True, methods=["get"])
    def elevation(self, request, pk=None):
        rack = self.get_object()
        scope = services.scope_for(request.user, "resource.view")
        labels = node_label_map()
        units = []
        devices = rack.devices.select_related("node").filter(u_start__isnull=False).order_by("-u_start")
        for d in devices:
            visible = scope.covers_path(d.node.path if d.node_id else None)
            units.append(
                {
                    "u_start": d.u_start,
                    "u_height": d.u_height,
                    "masked": not visible,
                    "device": d.pk if visible else None,
                    "name": d.name if visible else None,
                    "device_kind": d.device_kind if visible else None,
                    "status": d.status if visible else None,
                    "node_label": labels.get(d.node_id) if visible and d.node_id else None,
                }
            )
        used = sum(u["u_height"] for u in units)
        return Response({"rack": RackSerializer(rack).data, "units": units, "free_u": rack.height - used})


class DeviceViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """實體設備. 上架／下架就是改 rack + u_start；ops 只能動自己業務線的設備。"""

    # Writes lock the racks involved first, so two people racking into the same rack are
    # validated one after the other: the loser gets the friendly 400 instead of racing the
    # exclusion constraint (which Postgres may resolve as a deadlock).

    queryset = Device.objects.select_related("rack__idc", "owner")
    serializer_class = DeviceSerializer
    delete_permission = "resource.delete"
    filterset_fields = ["device_kind", "rack", "rack__idc", "status", "node"]
    search_fields = ["name", "sn", "asset_no", "ip", "mgmt_ip"]
    ordering_fields = ["name", "sn", "warranty_until", "u_start", "updated_at"]
    ordering = ["name"]

    @staticmethod
    def _lock_racks(*rack_ids):
        ids = sorted({int(r) for r in rack_ids if str(r).isdigit()})
        if ids:
            list(Rack.objects.select_for_update().filter(pk__in=ids).order_by("pk").values_list("pk", flat=True))

    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            self._lock_racks(request.data.get("rack"))
            return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        with transaction.atomic():
            current = Device.objects.filter(pk=kwargs.get("pk")).values_list("rack_id", flat=True).first()
            self._lock_racks(current, request.data.get("rack"))
            return super().update(request, *args, **kwargs)
