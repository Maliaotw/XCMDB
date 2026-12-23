from rest_framework import serializers

from .models import ApiToken, User


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})


class AccessTokenSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)


class UserBriefSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "name"]

    def get_name(self, obj: User) -> str:
        return str(obj)


class MeSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "name", "email", "is_superuser", "last_login"]

    def get_name(self, obj: User) -> str:
        return str(obj)


class ApiTokenSerializer(serializers.ModelSerializer):
    node_label = serializers.SerializerMethodField()
    active = serializers.BooleanField(read_only=True)
    expires_in_days = serializers.IntegerField(
        write_only=True, min_value=1, max_value=365, default=30, help_text="幾天後到期（1–365）"
    )

    class Meta:
        model = ApiToken
        fields = [
            "id",
            "name",
            "prefix",
            "codes",
            "node",
            "node_label",
            "expires_in_days",
            "expires_at",
            "last_used_at",
            "revoked_at",
            "active",
            "created_at",
        ]
        read_only_fields = ["prefix", "expires_at", "last_used_at", "revoked_at", "created_at"]

    def get_node_label(self, obj) -> str | None:
        return obj.node.full_name() if obj.node_id else None

    def validate_codes(self, codes):
        from apps.rbac import services
        from apps.rbac.registry import CODES

        codes = sorted(set(codes or []))
        if not codes:
            raise serializers.ValidationError("至少選一個權限碼")
        unknown = [c for c in codes if c not in CODES]
        if unknown:
            raise serializers.ValidationError(f"沒有這些權限碼：{', '.join(unknown)}")
        user = self.context["request"].user
        missing = [c for c in codes if not services.has_any(user, c)]
        if missing:
            raise serializers.ValidationError(f"你自己沒有這些權限：{', '.join(missing)}")
        return codes


class ApiTokenCreatedSerializer(ApiTokenSerializer):
    token = serializers.CharField(read_only=True, help_text="只會出現這一次，請立刻存好")

    class Meta(ApiTokenSerializer.Meta):
        fields = ApiTokenSerializer.Meta.fields + ["token"]
        read_only_fields = ApiTokenSerializer.Meta.read_only_fields + ["token"]
