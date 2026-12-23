from django.db.models import Count
from rest_framework import viewsets

from apps.rbac.drf import ScopedViewSetMixin

from .models import Cluster, Hypervisor, VCenter, VirtualMachine
from .serializers import ClusterSerializer, HypervisorSerializer, VCenterSerializer, VirtualMachineSerializer


class _Platform(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Virtualization inventory is platform-level; phase 2 collectors write it."""

    scope_field = None
    view_permission = "resource.view"


class _LineOwnedHidden:
    """vCenters a business line's own source brought in stay inside that line."""

    vcenter_lookup = "pk"

    def get_queryset(self):
        from apps.collect.visibility import line_owned_hidden

        hidden = line_owned_hidden(self.request.user, "vcenter")
        return super().get_queryset().exclude(**{f"{self.vcenter_lookup}__in": hidden})


class VCenterViewSet(_LineOwnedHidden, _Platform):
    queryset = VCenter.objects.annotate(cluster_count=Count("clusters")).order_by("name")
    serializer_class = VCenterSerializer


class ClusterViewSet(_LineOwnedHidden, _Platform):
    vcenter_lookup = "vcenter"

    queryset = (
        Cluster.objects.select_related("vcenter")
        .annotate(hypervisor_count=Count("hypervisors"))
        .order_by("vcenter__name", "name")
    )
    serializer_class = ClusterSerializer
    filterset_fields = ["vcenter"]


class HypervisorViewSet(_LineOwnedHidden, _Platform):
    vcenter_lookup = "cluster__vcenter"

    queryset = (
        Hypervisor.objects.select_related("cluster__vcenter", "device__node")
        .annotate(vm_count=Count("vms"))
        .order_by("name")
    )
    serializer_class = HypervisorSerializer
    filterset_fields = ["cluster", "cluster__vcenter"]
    search_fields = ["name", "ip"]


class VirtualMachineViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = VirtualMachine.objects.select_related("hypervisor")
    serializer_class = VirtualMachineSerializer
    filterset_fields = ["hypervisor", "hypervisor__cluster", "hypervisor__cluster__vcenter", "power_state", "node"]
    search_fields = ["name", "ip", "uuid"]
    ordering_fields = ["name", "cpu", "memory_gb", "updated_at"]
    ordering = ["name"]
