from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.serializers import NodeLabelMixin

from .models import Cluster, Hypervisor, VCenter, VirtualMachine


class VCenterSerializer(serializers.ModelSerializer):
    cluster_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = VCenter
        fields = ["id", "name", "host", "version", "cluster_count"]


class ClusterSerializer(serializers.ModelSerializer):
    vcenter_name = serializers.CharField(source="vcenter.name", read_only=True)
    hypervisor_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Cluster
        fields = ["id", "vcenter", "vcenter_name", "name", "hypervisor_count"]


class HypervisorSerializer(serializers.ModelSerializer):
    cluster_name = serializers.CharField(source="cluster.__str__", read_only=True)
    vm_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Hypervisor
        fields = [
            "id",
            "cluster",
            "cluster_name",
            "device",
            "name",
            "ip",
            "version",
            "cpu_cores",
            "memory_gb",
            "vm_count",
        ]


class VirtualMachineSerializer(NodeLabelMixin, serializers.ModelSerializer):
    node_label = serializers.SerializerMethodField()
    hypervisor_name = serializers.CharField(source="hypervisor.name", read_only=True, default=None)

    class Meta:
        model = VirtualMachine
        fields = [
            "id",
            "name",
            "uuid",
            "ip",
            "os",
            "cpu",
            "memory_gb",
            "disk_gb",
            "power_state",
            "status",
            "hypervisor",
            "hypervisor_name",
            "node",
            "node_label",
            "owner",
            "updated_at",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_node_label(self, obj):
        return super().get_node_label(obj)
