from rest_framework import viewsets

from apps.rbac.drf import ScopedViewSetMixin

from .models import CloudAccount, CloudDatabase, CloudInstance
from .serializers import CloudAccountSerializer, CloudDatabaseSerializer, CloudInstanceSerializer


class CloudAccountViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CloudAccount.objects.prefetch_related("regions__vpcs")
    serializer_class = CloudAccountSerializer
    scope_field = None
    filterset_fields = ["provider"]


class CloudInstanceViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CloudInstance.objects.select_related("region__account", "vpc")
    serializer_class = CloudInstanceSerializer
    filterset_fields = ["source", "region", "region__account", "vpc", "state", "node"]
    search_fields = ["name", "instance_id", "ip", "public_ip"]
    ordering_fields = ["name", "instance_type", "updated_at"]
    ordering = ["name"]


class CloudDatabaseViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CloudDatabase.objects.select_related("region__account", "vpc")
    serializer_class = CloudDatabaseSerializer
    filterset_fields = ["source", "region", "region__account", "vpc", "engine", "node"]
    search_fields = ["name", "db_id", "endpoint"]
    ordering = ["name"]
