from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.serializers import NodeLabelMixin

from .models import VPC, CloudAccount, CloudDatabase, CloudInstance, CloudRegion


class VPCSerializer(serializers.ModelSerializer):
    class Meta:
        model = VPC
        fields = ["id", "vpc_id", "name", "cidr"]


class CloudRegionSerializer(serializers.ModelSerializer):
    vpcs = VPCSerializer(many=True, read_only=True)

    class Meta:
        model = CloudRegion
        fields = ["id", "code", "name", "vpcs"]


class CloudAccountSerializer(serializers.ModelSerializer):
    regions = CloudRegionSerializer(many=True, read_only=True)

    class Meta:
        model = CloudAccount
        fields = ["id", "provider", "name", "account_id", "regions"]


class _CloudResource(NodeLabelMixin, serializers.ModelSerializer):
    node_label = serializers.SerializerMethodField()
    region_code = serializers.CharField(source="region.code", read_only=True)
    provider = serializers.CharField(source="source", read_only=True)
    account_name = serializers.CharField(source="region.account.name", read_only=True)
    vpc_name = serializers.CharField(source="vpc.__str__", read_only=True, default=None)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_node_label(self, obj):
        return super().get_node_label(obj)


class CloudInstanceSerializer(_CloudResource):
    class Meta:
        model = CloudInstance
        fields = [
            "id",
            "provider",
            "name",
            "instance_id",
            "instance_type",
            "ip",
            "public_ip",
            "state",
            "zone",
            "region",
            "region_code",
            "account_name",
            "vpc",
            "vpc_name",
            "node",
            "node_label",
            "owner",
            "tags",
            "gone_at",
            "updated_at",
        ]


class CloudDatabaseSerializer(_CloudResource):
    class Meta:
        model = CloudDatabase
        fields = [
            "id",
            "provider",
            "name",
            "db_id",
            "engine",
            "engine_version",
            "db_class",
            "endpoint",
            "region",
            "region_code",
            "account_name",
            "vpc",
            "vpc_name",
            "node",
            "node_label",
            "owner",
            "tags",
            "gone_at",
            "updated_at",
        ]
