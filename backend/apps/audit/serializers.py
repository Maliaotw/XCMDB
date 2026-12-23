from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.collect.visibility import HIDDEN, can_see_node

from .models import AuditLog


class AuditChangeSerializer(serializers.Serializer):
    field = serializers.CharField()
    label = serializers.CharField()
    old = serializers.CharField(allow_null=True)
    new = serializers.CharField(allow_null=True)


def redact_changes(request, changes) -> list[dict]:
    """A 業務線 field may name a line the reader can't see (a resource moved out of it): hide that name."""
    out = []
    for c in changes or []:
        c = dict(c)
        for side, key in (("old", "old_node_id"), ("new", "node_id")):
            if key in c and c[key] is not None and not can_see_node(request, c[key]):
                c[side] = HIDDEN
        c.pop("node_id", None)
        c.pop("old_node_id", None)
        c.pop("reason", None) if c.get("new") == HIDDEN else None
        out.append(c)
    return out


class AuditLogSerializer(serializers.ModelSerializer):
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    changes = serializers.SerializerMethodField()

    @extend_schema_field(AuditChangeSerializer(many=True))
    def get_changes(self, obj):
        return redact_changes(self.context.get("request"), obj.changes)

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "actor",
            "actor_name",
            "action",
            "action_label",
            "target_type",
            "target_id",
            "target_name",
            "node_name",
            "changes",
            "ip",
            "via",
            "created_at",
        ]
        read_only_fields = fields


class TimelineItemSerializer(serializers.Serializer):
    type = serializers.ChoiceField(
        choices=["audit", "change"], help_text="audit＝有人操作；change＝採集或佈建寫入的變更"
    )
    id = serializers.IntegerField()
    at = serializers.DateTimeField()
    actor_name = serializers.CharField(help_text="操作者；採集變更是來源名稱")
    action = serializers.CharField()
    action_label = serializers.CharField()
    target_type = serializers.CharField()
    target_id = serializers.CharField(allow_blank=True)
    target_name = serializers.CharField()
    node_name = serializers.CharField(allow_blank=True)
    changes = AuditChangeSerializer(many=True)


class TimelineSerializer(serializers.Serializer):
    items = TimelineItemSerializer(many=True)
    next = serializers.CharField(allow_null=True, help_text="下一頁的 before 參數；null＝沒有更舊的")
