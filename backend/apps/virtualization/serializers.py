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
    vm_count = serializers.IntegerField(read_only=True, help_text="這台 ESXi 上所有 VM 的數量（平台層級統計）")
    device = serializers.SerializerMethodField(help_text="對應的實體機；不在你的範圍時是 null")

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_device(self, obj):
        from apps.rbac.services import has_on_node

        request = self.context.get("request")
        if obj.device is None or request is None:
            return None
        return obj.device_id if has_on_node(request.user, "resource.view", obj.device.node) else None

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
            "gone_at",
            "updated_at",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_node_label(self, obj):
        return super().get_node_label(obj)
