from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import VMRequest


class VMRequestSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    os_label = serializers.CharField(source="get_os_display", read_only=True)
    provisioner_label = serializers.CharField(source="get_provisioner_display", read_only=True)
    node_label = serializers.SerializerMethodField()
    cluster_name = serializers.SerializerMethodField()
    requester_name = serializers.SerializerMethodField()
    approval_status = serializers.CharField(source="approval.status", read_only=True, default=None)
    decided_by_name = serializers.SerializerMethodField()
    decision_comment = serializers.CharField(source="approval.comment", read_only=True, default=None)

    class Meta:
        model = VMRequest
        fields = [
            "id",
            "requester",
            "requester_name",
            "node",
            "node_label",
            "cluster",
            "cluster_name",
            "name",
            "cpu",
            "memory_gb",
            "disk_gb",
            "network",
            "os",
            "os_label",
            "reason",
            "status",
            "status_label",
            "approval",
            "approval_status",
            "decided_by_name",
            "decision_comment",
            "provisioner",
            "provisioner_label",
            "vm",
            "vm_uuid",
            "attempts",
            "max_attempts",
            "error",
            "created_at",
            "submitted_at",
            "finished_at",
        ]
        read_only_fields = [
            "requester",
            "status",
            "approval",
            "provisioner",
            "vm",
            "vm_uuid",
            "attempts",
            "max_attempts",
            "error",
            "created_at",
            "submitted_at",
            "finished_at",
        ]

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        return obj.node.full_name()

    @extend_schema_field(serializers.CharField())
    def get_cluster_name(self, obj):
        """A vCenter that a line's own source brought in stays inside that line."""
        from apps.collect.visibility import HIDDEN, line_owned_hidden

        request = self.context.get("request")
        if request is not None:
            cache = getattr(request, "_xcmdb_hidden_vcenters", None)
            if cache is None:
                cache = request._xcmdb_hidden_vcenters = set(line_owned_hidden(request.user, "vcenter"))
            if obj.cluster.vcenter_id in cache:
                return HIDDEN
        return str(obj.cluster)

    @extend_schema_field(serializers.CharField())
    def get_requester_name(self, obj):
        return obj.requester.display_name or obj.requester.username

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_decided_by_name(self, obj):
        u = obj.approval.decided_by if obj.approval_id else None
        return (u.display_name or u.username) if u else None

    def validate_node(self, node):
        if node.kind != "env":
            raise serializers.ValidationError("請選到環境（例如 prod、staging），VM 才知道掛在哪裡")
        return node


class VMRequestDetailSerializer(VMRequestSerializer):
    class Meta(VMRequestSerializer.Meta):
        fields = VMRequestSerializer.Meta.fields + ["log"]
        read_only_fields = VMRequestSerializer.Meta.read_only_fields + ["log"]
