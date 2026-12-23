from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.serializers import UserBriefSerializer

from .models import Resource


class NodeLabelMixin:
    def get_node_label(self, obj) -> str | None:
        if obj.node_id is None:
            return None
        labels = self.context.get("node_labels")
        if labels is None:
            from .naming import node_label_map

            labels = self.context["node_labels"] = node_label_map()
        return labels.get(obj.node_id)


class ResourceSerializer(NodeLabelMixin, serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    source_label = serializers.CharField(source="get_source_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    managed_state_label = serializers.CharField(source="get_managed_state_display", read_only=True)
    node_label = serializers.SerializerMethodField()
    owner_detail = UserBriefSerializer(source="owner", read_only=True)
    collected_by_name = serializers.SerializerMethodField(help_text="看不到的來源顯示「（範圍外）」")

    class Meta:
        model = Resource
        fields = [
            "id",
            "kind",
            "kind_label",
            "source",
            "source_label",
            "name",
            "ip",
            "status",
            "status_label",
            "managed_state",
            "managed_state_label",
            "node",
            "node_label",
            "owner",
            "owner_detail",
            "tags",
            "remark",
            "collected_by",
            "collected_by_name",
            "last_seen_at",
            "gone_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["kind", "source", "name", "ip", "managed_state", "created_at", "updated_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_node_label(self, obj):
        return super().get_node_label(obj)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_collected_by_name(self, obj):
        from apps.collect.visibility import source_name

        return source_name(self.context.get("request"), obj.collected_by)

    def validate_tags(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("標籤要是 key: value 物件")
        return value


class ResourceLinkSerializer(serializers.Serializer):
    """A hop in the 機房鏈 / 雲端鏈, e.g. 機房 → 機櫃 → 實體機 → ESXi → VM."""

    type = serializers.CharField()
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    resource_id = serializers.IntegerField(allow_null=True, help_text="可以點進資源詳情時才有")


class ResourceDetailSerializer(ResourceSerializer):
    chain = serializers.SerializerMethodField()
    detail = serializers.SerializerMethodField()

    class Meta(ResourceSerializer.Meta):
        fields = ResourceSerializer.Meta.fields + ["chain", "detail"]

    @extend_schema_field(ResourceLinkSerializer(many=True))
    def get_chain(self, obj):
        from .chain import chain_of

        return chain_of(obj, self.context["request"].user)

    @extend_schema_field(serializers.DictField())
    def get_detail(self, obj):
        from .chain import detail_of

        return detail_of(obj)
