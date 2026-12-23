from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.serializers import UserBriefSerializer

from .models import BusinessNode, NodeKind


class BusinessNodeSerializer(serializers.ModelSerializer):
    owner_detail = UserBriefSerializer(source="owner", read_only=True)

    class Meta:
        model = BusinessNode
        fields = [
            "id",
            "name",
            "code",
            "kind",
            "parent",
            "path",
            "depth",
            "owner",
            "owner_detail",
            "description",
            "sort",
        ]
        read_only_fields = ["path", "depth"]

    def validate(self, attrs):
        changing_kind = self.instance is not None and attrs.get("kind", self.instance.kind) != self.instance.kind
        if changing_kind and self.instance.children.exists():
            raise serializers.ValidationError({"kind": "底下還有節點，不能改層級"})
        instance = BusinessNode(**{**self._current(), **attrs})
        instance.clean()
        return attrs

    def _current(self) -> dict:
        if self.instance is None:
            return {}
        return {
            "pk": self.instance.pk,
            "path": self.instance.path,
            "name": self.instance.name,
            "code": self.instance.code,
            "kind": self.instance.kind,
            "parent": self.instance.parent,
        }


class TreeNodeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    code = serializers.CharField()
    kind = serializers.ChoiceField(choices=NodeKind.choices)
    parent = serializers.IntegerField(allow_null=True)
    accessible = serializers.BooleanField(help_text="false 代表只是為了顯示路徑，沒有權限看它底下的資源")
    resource_count = serializers.IntegerField(help_text="子樹內你看得到的資源數")
    children = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_children(self, obj):
        return TreeNodeSerializer(obj["children"], many=True).data


class BusinessTreeSerializer(serializers.Serializer):
    nodes = TreeNodeSerializer(many=True)
    unassigned_count = serializers.IntegerField(
        allow_null=True, help_text="未歸屬資源數；只有綁在公司節點的人看得到，其他人是 null"
    )
