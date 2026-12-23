from rest_framework import mixins, viewsets

from apps.rbac.drf import ScopedViewSetMixin

from .filters import ResourceFilter
from .models import Resource
from .serializers import ResourceDetailSerializer, ResourceSerializer


class ResourceViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """統一資源清單：機房設備、VM、雲主機、雲資料庫同一張表、同一種欄位.

    PATCH 只改共用欄位：業務線節點、負責人、狀態、標籤、備註（＝指派業務線）。
    """

    queryset = Resource.objects.select_related("owner", "collected_by")
    filterset_class = ResourceFilter
    ordering_fields = ["name", "kind", "source", "ip", "status", "updated_at", "last_seen_at"]
    ordering = ["name", "id"]
    http_method_names = ["get", "patch", "head", "options"]

    def get_serializer_class(self):
        return ResourceDetailSerializer if self.action == "retrieve" else ResourceSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "retrieve":
            qs = qs.select_related(
                "device__rack__idc",
                "device__hypervisor__cluster__vcenter",
                "virtualmachine__hypervisor__cluster__vcenter",
                "virtualmachine__hypervisor__device__rack__idc",
                "cloudinstance__region__account",
                "cloudinstance__vpc",
                "clouddatabase__region__account",
                "clouddatabase__vpc",
            )
        return qs
