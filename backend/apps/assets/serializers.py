from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.serializers import UserBriefSerializer
from apps.inventory.serializers import NodeLabelMixin

from .models import IDC, Device, Rack


class IDCSerializer(serializers.ModelSerializer):
    rack_count = serializers.IntegerField(read_only=True)
    device_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = IDC
        fields = ["id", "name", "code", "address", "contact", "remark", "rack_count", "device_count"]


class RackSerializer(serializers.ModelSerializer):
    idc_name = serializers.CharField(source="idc.name", read_only=True)
    used_u = serializers.IntegerField(read_only=True)
    device_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Rack
        fields = ["id", "idc", "idc_name", "name", "height", "max_power_w", "remark", "used_u", "device_count"]

    def validate_height(self, value):
        if not 1 <= value <= 60:
            raise serializers.ValidationError("高度要在 1 到 60U 之間")
        if self.instance is not None:
            highest = max((d.u_end or 0 for d in self.instance.devices.all()), default=0)
            if value < highest:
                raise serializers.ValidationError(f"已經有設備放到 U{highest}，不能改小")
        return value


class DeviceSerializer(NodeLabelMixin, serializers.ModelSerializer):
    node_label = serializers.SerializerMethodField()
    owner_detail = UserBriefSerializer(source="owner", read_only=True)
    rack_name = serializers.CharField(source="rack.__str__", read_only=True, default=None)
    u_end = serializers.IntegerField(read_only=True)

    class Meta:
        model = Device
        fields = [
            "id",
            "name",
            "device_kind",
            "sn",
            "asset_no",
            "manufacturer",
            "model",
            "ip",
            "mgmt_ip",
            "cpu_cores",
            "memory_gb",
            "disk_gb",
            "warranty_until",
            "status",
            "rack",
            "rack_name",
            "u_start",
            "u_height",
            "u_end",
            "node",
            "node_label",
            "owner",
            "owner_detail",
            "tags",
            "remark",
            "updated_at",
        ]
        read_only_fields = ["updated_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_node_label(self, obj):
        return super().get_node_label(obj)

    def validate(self, attrs):
        probe = Device(**{**self._current(), **attrs})
        if probe.rack_id is None:
            probe.u_start = None
            attrs["u_start"] = None
        try:
            probe.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        return attrs

    def _current(self) -> dict:
        if self.instance is None:
            return {}
        fields = ["rack", "u_start", "u_height", "name"]
        return {"pk": self.instance.pk, **{f: getattr(self.instance, f) for f in fields}}


class RackUnitSerializer(serializers.Serializer):
    u_start = serializers.IntegerField()
    u_height = serializers.IntegerField()
    masked = serializers.BooleanField(help_text="true：這台設備不在你的權限範圍，只顯示佔用")
    device = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(allow_null=True)
    device_kind = serializers.CharField(allow_null=True)
    status = serializers.CharField(allow_null=True)
    node_label = serializers.CharField(allow_null=True)


class RackElevationSerializer(serializers.Serializer):
    rack = RackSerializer()
    units = RackUnitSerializer(many=True)
    free_u = serializers.IntegerField()
