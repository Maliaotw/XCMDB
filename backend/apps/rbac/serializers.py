from rest_framework import serializers

from apps.accounts.serializers import UserBriefSerializer

from .models import Permission, Role, RoleBinding


class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ["code", "name", "group"]


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SlugRelatedField(slug_field="code", many=True, read_only=True)

    class Meta:
        model = Role
        fields = ["id", "code", "name", "description", "builtin", "permissions"]


class RoleBindingSerializer(serializers.ModelSerializer):
    user_detail = UserBriefSerializer(source="user", read_only=True)
    role_name = serializers.CharField(source="role.name", read_only=True)
    node_name = serializers.CharField(source="node.name", read_only=True)
    group_name = serializers.CharField(source="group.name", read_only=True, default=None)

    class Meta:
        model = RoleBinding
        fields = [
            "id",
            "user",
            "user_detail",
            "group",
            "group_name",
            "role",
            "role_name",
            "node",
            "node_name",
            "created_at",
        ]
        read_only_fields = ["created_at"]

    def validate(self, attrs):
        if bool(attrs.get("user")) == bool(attrs.get("group")):
            raise serializers.ValidationError("使用者和群組要擇一")
        return attrs


class ScopeSerializer(serializers.Serializer):
    everything = serializers.BooleanField(help_text="true：整間公司（含未歸屬）")
    node_ids = serializers.ListField(child=serializers.IntegerField(), help_text="綁定的業務線節點，含其子樹")


class MyPermissionsSerializer(serializers.Serializer):
    is_superuser = serializers.BooleanField()
    codes = serializers.ListField(child=serializers.CharField())
    scopes = serializers.DictField(child=ScopeSerializer())
