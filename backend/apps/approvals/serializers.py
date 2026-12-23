from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import ApprovalRequest
from .services import can_decide


def _name(u):
    return (u.display_name or u.username) if u else None


class ApprovalRequestSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    node_label = serializers.SerializerMethodField()
    requester_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()
    subject_id = serializers.SerializerMethodField(help_text="對應的單據：VM 申請的 id，或配置下發任務的 id（看 kind）")
    can_decide = serializers.SerializerMethodField(help_text="目前登入者能不能核准或駁回")

    class Meta:
        model = ApprovalRequest
        fields = [
            "id",
            "kind",
            "kind_label",
            "title",
            "node",
            "node_label",
            "requester",
            "requester_name",
            "status",
            "status_label",
            "decided_by",
            "decided_by_name",
            "decided_at",
            "comment",
            "created_at",
            "subject_id",
            "can_decide",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField())
    def get_node_label(self, obj):
        return obj.node.full_name()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_requester_name(self, obj):
        return _name(obj.requester)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_decided_by_name(self, obj):
        return _name(obj.decided_by)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_subject_id(self, obj):
        for related in ("vm_request", "config_run"):
            try:
                return getattr(obj, related).pk
            except AttributeError:
                continue
        return None

    @extend_schema_field(serializers.BooleanField())
    def get_can_decide(self, obj):
        request = self.context.get("request")
        return bool(request) and obj.status == "pending" and can_decide(request.user, obj)


class DecisionSerializer(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, max_length=2000, default="")
