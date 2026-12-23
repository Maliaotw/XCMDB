from django.db.models import Count
from rest_framework import viewsets

from apps.rbac.drf import ScopedViewSetMixin

from .models import Cluster, Hypervisor, VCenter, VirtualMachine
from .serializers import ClusterSerializer, HypervisorSerializer, VCenterSerializer, VirtualMachineSerializer


class _Platform(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Virtualization inventory is platform-level; phase 2 collectors write it."""

    scope_field = None
    view_permission = "resource.view"


class VCenterViewSet(_Platform):
    queryset = VCenter.objects.annotate(cluster_count=Count("clusters"))
    serializer_class = VCenterSerializer


class ClusterViewSet(_Platform):
    queryset = Cluster.objects.select_related("vcenter").annotate(hypervisor_count=Count("hypervisors"))
    serializer_class = ClusterSerializer
    filterset_fields = ["vcenter"]


class HypervisorViewSet(_Platform):
    queryset = Hypervisor.objects.select_related("cluster__vcenter").annotate(vm_count=Count("vms"))
    serializer_class = HypervisorSerializer
    filterset_fields = ["cluster", "cluster__vcenter"]
    search_fields = ["name", "ip"]


class VirtualMachineViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = VirtualMachine.objects.select_related("hypervisor")
    serializer_class = VirtualMachineSerializer
    filterset_fields = ["hypervisor", "hypervisor__cluster", "power_state", "node"]
    search_fields = ["name", "ip", "uuid"]
    ordering_fields = ["name", "cpu", "memory_gb", "updated_at"]
    ordering = ["name"]
